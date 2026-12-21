"""超大 PDF 分块转换：切片 → 逐块 pdf2docx → 合并成一个 DOCX。

为什么需要：pdf2docx 的版面分析阶段（`page.get_texttrace`）随页数超线性变慢，
911 页、111 MB 的样本跑 4 分钟仍未进入逐页转换。按 100 页切片后单块 39 秒，
整份可按块推进、可显示进度、可对单块设超时，行为从「不可预测」变成「线性可估」。

合并有两条路径：
- 默认走 **zip 级合并**：直接在 OPC 包上干——复制 `document.xml` 的 body 片段、
  按字节拷 media、改写 rId 关系。不做 XML 对象模型往返、不逐张解析图片尺寸，
  911 页 3236 张图的合并从数分钟降到十几秒。
- 遇到编号列表（`w:numPr`，会牵扯 numbering.xml 的 id 重排）时退回
  **python-docx 合并**，用 `get_or_add_image()` 重建图片关系，慢但不易出错。
"""

from __future__ import annotations

import copy
import hashlib
import io
import os
import posixpath
import zipfile
from pathlib import Path
from typing import Any

from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml.ns import qn
from lxml import etree

from convert_tool.domain.exceptions import ConversionError

from .input_guard import check_archive_limits

_R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
# 需要改写的 rId 属性：图片嵌入/外链、超链接、图表引用
_RID_ATTRS = ("embed", "link", "id", "pict", "dm", "lo", "qs", "cs")

# 超过该页数走分块路径；单块页数
CHUNK_THRESHOLD_PAGES = 200
CHUNK_SIZE_PAGES = 100
# 中等篇幅也值得分块并行：实测论文类 PDF 有「单页 40 秒」的慢页（公式/图注密集页），
# 页数不到 200 但整份要 3–12 分钟；30 页起按 10 页切片并行。为什么是 10 而不是 15：
# 图册型论文（单页挂上千张小图）的慢页会拖住整块，切细后尾巴更短——同机 6 进程实测
# `公开-arxiv_cs_lg_02.pdf`（54 页）15 页/块 38.7 s、8 页/块 34.3 s、5 页/块 30.2 s；
# 而 100 页报告 10 页/块 13.8 s、15 页/块 14.3 s，几乎无差。
AUTO_CHUNK_THRESHOLD_PAGES = 30
AUTO_CHUNK_SIZE_PAGES = 10
# 重页（重排版源头）：单页挂几百上千张小图，或几千条矢量路径，pdf2docx 单页就要
# 十几秒（`公开-arxiv_cs_lg_02.pdf` 第 26 页 4955 条路径，单页 20.6 s）。这类文档改按
# 5 页切片，让重页与普通页混排到不同进程。实测 54 页论文 10 页/块 41.7 s、5 页/块
# 31.1 s；而同机 100 页报告 5 页/块只多 0.5 s 左右，靠这条判据两头都不吃亏。
# 图片阈值与 `image_flatten` 的栅格化触发线保持一致。
DENSE_PAGE_IMAGES = 200
HEAVY_PAGE_DRAWINGS = 400
FINE_CHUNK_SIZE_PAGES = 5

_DOC_PART = "word/document.xml"
_DOC_RELS = "word/_rels/document.xml.rels"
_CONTENT_TYPES = "[Content_Types].xml"

# 每个分块进程的峰值内存实测约 0.8 GB（pdf2docx 解析大页 + 图片解码），
# 并发数按「CPU 核数」与「可用内存」两头取小，避免小内存机器被系统杀掉进程。
_WORKER_MEMORY_GB = 0.85
_WORKER_MEMORY_SHARE = 0.4  # 分块进程最多占用物理内存的 40%
_MEMORY_RESERVE_GB = 1.0  # 分块阶段给主进程、PDF 切片对象和系统预留；Office 计页在进程池关闭后
_MAX_WORKERS = 6  # 实测 6 之后不再提速（100 页 18.9 s / 911 页 151.5 s）


def _unix_physical_memory_gb(name: str) -> float | None:
    sysconf = getattr(os, "sysconf", None)
    sysconf_names = getattr(os, "sysconf_names", None)
    if not (callable(sysconf) and sysconf_names and "SC_PAGE_SIZE" in sysconf_names):
        return None
    try:  # pragma: no cover - Linux/macOS
        pages = sysconf(name)
        size = sysconf("SC_PAGE_SIZE")
        return pages * size / 1024**3
    except (ValueError, OSError):  # pragma: no cover - 平台差异
        return None


def _windows_memory_gb() -> tuple[float | None, float | None]:  # pragma: no cover - Windows 专用
    try:
        import ctypes

        class _MemoryStatus(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = _MemoryStatus()
        status.dwLength = ctypes.sizeof(_MemoryStatus)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return None, None
        return status.ullTotalPhys / 1024**3, status.ullAvailPhys / 1024**3
    except Exception:  # noqa: BLE001 - 拿不到内存就退回只看 CPU
        return None, None


def total_memory_gb() -> float | None:
    """物理内存总量（GB）；取不到返回 None。"""
    unix_memory = _unix_physical_memory_gb("SC_PHYS_PAGES")
    if unix_memory is not None:
        return unix_memory
    if os.name == "nt":
        return _windows_memory_gb()[0]
    return None


def available_memory_gb() -> float | None:
    """当前可用物理内存（GB）；取不到返回 None。"""
    unix_memory = _unix_physical_memory_gb("SC_AVPHYS_PAGES")
    if unix_memory is not None:
        return unix_memory
    if os.name == "nt":
        return _windows_memory_gb()[1]
    return None


def default_chunk_workers() -> int:
    """分块并发的默认进程数：`CONVERT_CHUNK_WORKERS` 优先，否则按 CPU/内存推导。

    16 逻辑核 / 15 GB 实测：1 进程 32.5 s、3 进程 20.9 s、6 进程 18.9 s、8 进程
    19.9 s（100 页文本层）。所以上限 6，小机器按内存比例下调。
    """
    override = os.environ.get("CONVERT_CHUNK_WORKERS", "").strip()
    if override:
        try:
            return max(1, int(override))
        except ValueError:
            pass
    cpu = os.cpu_count() or 2
    workers = max(2, cpu // 2)
    memory = total_memory_gb()
    if memory is not None:
        affordable = int(memory * _WORKER_MEMORY_SHARE / _WORKER_MEMORY_GB)
        workers = min(workers, max(1, affordable))
    available = available_memory_gb()
    if available is not None:
        if memory is not None:
            available = min(available, memory)
        usable = max(0.0, available - _MEMORY_RESERVE_GB)
        available_workers = int(usable / _WORKER_MEMORY_GB)
        workers = min(workers, max(1, available_workers))
    return max(1, min(_MAX_WORKERS, workers))


def chunk_pages(default: int) -> int:
    """单块页数：`CONVERT_CHUNK_PAGES` 可覆盖，便于按机器调优（默认按篇幅档位）。"""
    override = os.environ.get("CONVERT_CHUNK_PAGES", "").strip()
    if override:
        try:
            return max(1, int(override))
        except ValueError:
            pass
    return default


def has_dense_pages(
    path: Path,
    threshold: int = DENSE_PAGE_IMAGES,
    drawings_threshold: int = HEAVY_PAGE_DRAWINGS,
) -> bool:
    """文档里是否有「重页」：单页 ≥ threshold 张图，或 ≥ drawings_threshold 条矢量路径。

    这类页在 pdf2docx 里是耗时尖峰（上万次图片对象 / 路径解析），切片时留在一大块里
    会让整块变成串行瓶颈。只做计数，不动内容，因此不影响精度。
    """
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    from .source_cache import active_cache_for

    cache = active_cache_for(path)
    if cache is not None:
        document = cache.document
        owned = False
    else:
        pymupdf = load_pymupdf()
        document = pymupdf.open(str(path))
        owned = True
    try:
        for index in range(document.page_count):
            page = document[index]
            if len(page.get_images(full=True)) >= threshold:
                return True
            if drawings_threshold and len(page.get_drawings()) >= drawings_threshold:
                return True
    except Exception:  # noqa: BLE001 - 坏页不应影响切片决策
        return False
    finally:
        if owned:
            document.close()
    return False


def slice_size_for(path: Path, default: int = AUTO_CHUNK_SIZE_PAGES) -> int:
    """按文档形态给中等篇幅文档选切片粒度（图册型切细，其余用默认）。"""
    if has_dense_pages(path):
        return max(1, min(FINE_CHUNK_SIZE_PAGES, default))
    return default


def page_count(pdf_path: Path) -> int:
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    from .source_cache import active_cache_for

    cache = active_cache_for(pdf_path)
    if cache is not None:
        return cache.page_count
    pymupdf = load_pymupdf()
    document = pymupdf.open(str(pdf_path))
    try:
        return document.page_count
    finally:
        document.close()


def split_pdf(pdf_path: Path, folder: Path, size: int = CHUNK_SIZE_PAGES) -> list[Path]:
    """按页数切片，返回切片路径列表；`insert_pdf` 只复制被选页面的资源。"""
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    pymupdf = load_pymupdf()
    source = pymupdf.open(str(pdf_path))
    parts: list[Path] = []
    try:
        total = source.page_count
        for start in range(0, total, size):
            end = min(start + size, total)
            part = pymupdf.open()
            try:
                part.insert_pdf(source, from_page=start, to_page=end - 1)
                target = folder / f"chunk_{start:04d}_{end:04d}.pdf"
                part.save(str(target), garbage=3, deflate=True)
                parts.append(target)
            finally:
                part.close()
    finally:
        source.close()
    return parts


def _rewrite_rids(element, mapping: dict[str, str]) -> None:
    """把元素树里的 rId 按 mapping 改写。"""
    for node in element.iter():
        for attr in list(node.attrib):
            if not attr.startswith(f"{{{_R_NS}}}"):
                continue
            key = attr.split("}", 1)[1]
            if key in _RID_ATTRS:
                value = node.attrib[attr]
                if value in mapping:
                    node.attrib[attr] = mapping[value]


def merge_docx(parts: list[Path], target: Path) -> None:
    """把多个 DOCX 依次合并到第一个，最后另存为 target。"""
    if not parts:
        raise ConversionError("没有可合并的 DOCX 分块")
    if len(parts) == 1:
        target.write_bytes(parts[0].read_bytes())
        return
    if _merge_zip(parts, target):
        return
    _merge_python_docx(parts, target)


# --------------------------------------------------------------------------- #
# 快路径：zip(OPC) 级合并
# --------------------------------------------------------------------------- #


def _read_zip(path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(path) as archive:
        check_archive_limits(archive, path, "Word 文档")
        return {name: archive.read(name) for name in archive.namelist()}


def _body_of(document_xml: bytes):
    root = etree.fromstring(document_xml)
    body = root.find(qn("w:body"))
    if body is None:
        raise ConversionError("document.xml 缺少 w:body")
    return root, body


def _page_break_element():
    xml = (
        '<w:p xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:r><w:br w:type="page"/></w:r></w:p>'
    )
    return etree.fromstring(xml)


class _OpcMergeState:
    """OPC 合并过程的关系/部件命名状态，封装去重与 content-type 补齐。"""

    def __init__(self, base_entries: dict[str, bytes], rels_root, ct_root) -> None:
        self.base_entries = base_entries
        self.rels_root = rels_root
        self.ct_root = ct_root
        self.known_names = set(base_entries)
        self.used_rids = {rel.get("Id") for rel in rels_root}
        self.by_hash = {
            hashlib.sha1(blob).hexdigest(): name
            for name, blob in base_entries.items()
            if name.startswith("word/media/")
        }
        self._rid_counter = 0

    def new_rid(self) -> str:
        while True:
            self._rid_counter += 1
            candidate = f"rIdMerge{self._rid_counter}"
            if candidate not in self.used_rids:
                self.used_rids.add(candidate)
                return candidate

    def unique_name(self, name: str) -> str:
        if name not in self.known_names:
            self.known_names.add(name)
            return name
        stem, _, ext = name.rpartition(".")
        index = 1
        while True:
            candidate = f"{stem}_m{index}.{ext}"
            if candidate not in self.known_names:
                self.known_names.add(candidate)
                return candidate
            index += 1

    def ensure_content_type(self, chunk_entries: dict[str, bytes], partname: str) -> None:
        ext = partname.rsplit(".", 1)[-1].lower()
        if any(
            d.get("Extension", "").lower() == ext
            for d in self.ct_root.findall(f"{{{_CT_NS}}}Default")
        ):
            return
        content_type = None
        chunk_ct = chunk_entries.get(_CONTENT_TYPES)
        if chunk_ct:
            for default in etree.fromstring(chunk_ct).findall(f"{{{_CT_NS}}}Default"):
                if default.get("Extension", "").lower() == ext:
                    content_type = default.get("ContentType")
                    break
        if content_type is None:
            return
        default = etree.SubElement(self.ct_root, f"{{{_CT_NS}}}Default")
        default.set("Extension", ext)
        default.set("ContentType", content_type)

    def attach_relation(self, chunk_entries: dict[str, bytes], rel) -> str | None:
        """复制一条关系：外部链接直接改写，内部部件按内容哈希去重后入包。"""
        rid = self.new_rid()
        rel_type = rel.get("Type")
        if rel.get("TargetMode") == "External":
            node_rel = etree.SubElement(self.rels_root, f"{{{_PKG_REL_NS}}}Relationship")
            node_rel.set("Id", rid)
            node_rel.set("Type", rel_type)
            node_rel.set("Target", rel.get("Target"))
            node_rel.set("TargetMode", "External")
            return rid
        source_part = posixpath.normpath(posixpath.join("word", rel.get("Target")))
        if source_part not in chunk_entries:
            return None
        blob = chunk_entries[source_part]
        digest = hashlib.sha1(blob).hexdigest()
        new_part = self.by_hash.get(digest)
        if new_part is None:
            new_part = self.unique_name(source_part)
            self.base_entries[new_part] = blob
            self.by_hash[digest] = new_part
            self.ensure_content_type(chunk_entries, new_part)
        node_rel = etree.SubElement(self.rels_root, f"{{{_PKG_REL_NS}}}Relationship")
        node_rel.set("Id", rid)
        node_rel.set("Type", rel_type)
        node_rel.set("Target", posixpath.relpath(new_part, "word"))
        return rid


def _clone_chunk_body(chunk_entries: dict[str, bytes]) -> tuple[list, Any] | None:
    """复制分块 body 内容；含编号列表时返回 None 交给 python-docx 慢路径。"""
    if _DOC_PART not in chunk_entries or _DOC_RELS not in chunk_entries:
        return None
    _, chunk_body = _body_of(chunk_entries[_DOC_PART])
    cloned = []
    for element in chunk_body.iterchildren():
        if element.tag == qn("w:sectPr"):
            continue
        if element.findall(".//" + qn("w:numPr")):
            return None  # 编号列表交给慢路径，避免 numbering.xml id 冲突
        cloned.append(copy.deepcopy(element))
    return cloned, etree.fromstring(chunk_entries[_DOC_RELS])


def _remap_chunk_rids(
    state: _OpcMergeState,
    chunk_entries: dict[str, bytes],
    chunk_rels: dict,
    cloned: list,
) -> None:
    mapping: dict[str, str] = {}
    for element in cloned:
        for node in element.iter():
            for attr, value in list(node.attrib.items()):
                if not attr.startswith(f"{{{_R_NS}}}"):
                    continue
                if attr.split("}", 1)[1] not in _RID_ATTRS or value in mapping:
                    continue
                rel = chunk_rels.get(value)
                if rel is None:
                    continue
                rid = state.attach_relation(chunk_entries, rel)
                if rid is not None:
                    mapping[value] = rid
    for element in cloned:
        _rewrite_rids(element, mapping)


def _merge_zip(parts: list[Path], target: Path) -> bool:
    """直接在 OPC 包层面拼接；遇到编号列表返回 False 交给慢路径。"""
    base_entries = _read_zip(parts[0])
    for name in (_DOC_PART, _DOC_RELS, _CONTENT_TYPES):
        if name not in base_entries:
            return False

    root, body = _body_of(base_entries[_DOC_PART])
    section = body.find(qn("w:sectPr"))
    if section is not None:
        body.remove(section)

    state = _OpcMergeState(
        base_entries,
        etree.fromstring(base_entries[_DOC_RELS]),
        etree.fromstring(base_entries[_CONTENT_TYPES]),
    )

    for part in parts[1:]:
        chunk_entries = _read_zip(part)
        prepared = _clone_chunk_body(chunk_entries)
        if prepared is None:
            return False
        cloned, chunk_rels_root = prepared
        chunk_rels = {rel.get("Id"): rel for rel in chunk_rels_root}
        _remap_chunk_rids(state, chunk_entries, chunk_rels, cloned)
        body.append(_page_break_element())
        for element in cloned:
            body.append(element)

    if section is not None:
        body.append(section)

    base_entries[_DOC_PART] = etree.tostring(
        root, xml_declaration=True, encoding="UTF-8", standalone=True
    )
    base_entries[_DOC_RELS] = etree.tostring(
        state.rels_root, xml_declaration=True, encoding="UTF-8", standalone=True
    )
    base_entries[_CONTENT_TYPES] = etree.tostring(
        state.ct_root, xml_declaration=True, encoding="UTF-8", standalone=True
    )

    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, blob in base_entries.items():
            archive.writestr(name, blob)
    return True


# --------------------------------------------------------------------------- #
# 慢路径：python-docx 对象模型合并（编号列表等场景的兜底）
# --------------------------------------------------------------------------- #


def _page_break():
    from docx.oxml import OxmlElement

    paragraph = OxmlElement("w:p")
    run = OxmlElement("w:r")
    br = OxmlElement("w:br")
    br.set(qn("w:type"), "page")
    run.append(br)
    paragraph.append(run)
    return paragraph


def _merge_python_docx(parts: list[Path], target: Path) -> None:
    base = Document(str(parts[0]))
    body = base.element.body
    section = body.find(qn("w:sectPr"))

    def append(element) -> None:
        # sectPr 必须是 body 的最后一个元素，新内容插在它前面
        if section is not None:
            section.addprevious(element)
        else:
            body.append(element)

    for part in parts[1:]:
        chunk = Document(str(part))
        mapping: dict[str, str] = {}
        for rid, rel in chunk.part.rels.items():
            if rel.reltype == RT.IMAGE:
                new_rid, _ = base.part.get_or_add_image(io.BytesIO(rel.target_part.blob))
                mapping[rid] = new_rid
            elif rel.is_external:
                mapping[rid] = base.part.relate_to(rel.target_ref, rel.reltype, is_external=True)
        # 分块之间加分页，避免两段内容粘在同一页
        append(_page_break())
        for element in chunk.element.body.iterchildren():
            if element.tag == qn("w:sectPr"):
                continue
            cloned = copy.deepcopy(element)
            _rewrite_rids(cloned, mapping)
            append(cloned)
    base.save(str(target))
