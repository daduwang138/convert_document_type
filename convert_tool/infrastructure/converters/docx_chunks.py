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
import posixpath
import zipfile
from pathlib import Path

from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml.ns import qn
from lxml import etree

_R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_CT_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
# 需要改写的 rId 属性：图片嵌入/外链、超链接、图表引用
_RID_ATTRS = ("embed", "link", "id", "pict", "dm", "lo", "qs", "cs")

# 超过该页数走分块路径；单块页数
CHUNK_THRESHOLD_PAGES = 200
CHUNK_SIZE_PAGES = 100
# 中等篇幅也值得分块并行：实测论文类 PDF 有「单页 40 秒」的慢页（公式/图注密集页），
# 页数不到 200 但整份要 3–12 分钟；30 页起按 15 页切片，3 进程并行。
AUTO_CHUNK_THRESHOLD_PAGES = 30
AUTO_CHUNK_SIZE_PAGES = 15

_DOC_PART = "word/document.xml"
_DOC_RELS = "word/_rels/document.xml.rels"
_CONTENT_TYPES = "[Content_Types].xml"


def page_count(pdf_path: Path) -> int:
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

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
        raise ValueError("没有可合并的 DOCX 分块")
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
        return {name: archive.read(name) for name in archive.namelist()}


def _body_of(document_xml: bytes):
    root = etree.fromstring(document_xml)
    body = root.find(qn("w:body"))
    if body is None:
        raise ValueError("document.xml 缺少 w:body")
    return root, body


def _page_break_element():
    xml = (
        '<w:p xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:r><w:br w:type="page"/></w:r></w:p>'
    )
    return etree.fromstring(xml)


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

    rels_root = etree.fromstring(base_entries[_DOC_RELS])
    used_rids = {rel.get("Id") for rel in rels_root}
    rid_counter = 0

    def new_rid() -> str:
        nonlocal rid_counter
        while True:
            rid_counter += 1
            candidate = f"rIdMerge{rid_counter}"
            if candidate not in used_rids:
                used_rids.add(candidate)
                return candidate

    ct_root = etree.fromstring(base_entries[_CONTENT_TYPES])
    known_names = set(base_entries)
    # 相同图片只入包一次（分块之间常有重复的 logo/水印），按内容哈希去重
    by_hash = {
        hashlib.sha1(blob).hexdigest(): name
        for name, blob in base_entries.items()
        if name.startswith("word/media/")
    }

    def unique_name(name: str) -> str:
        if name not in known_names:
            known_names.add(name)
            return name
        stem, _, ext = name.rpartition(".")
        index = 1
        while True:
            candidate = f"{stem}_m{index}.{ext}"
            if candidate not in known_names:
                known_names.add(candidate)
                return candidate
            index += 1

    def ensure_content_type(chunk_entries: dict[str, bytes], partname: str) -> None:
        ext = partname.rsplit(".", 1)[-1].lower()
        if any(
            d.get("Extension", "").lower() == ext for d in ct_root.findall(f"{{{_CT_NS}}}Default")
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
        default = etree.SubElement(ct_root, f"{{{_CT_NS}}}Default")
        default.set("Extension", ext)
        default.set("ContentType", content_type)

    for part in parts[1:]:
        chunk_entries = _read_zip(part)
        if _DOC_PART not in chunk_entries or _DOC_RELS not in chunk_entries:
            return False
        chunk_rels = {rel.get("Id"): rel for rel in etree.fromstring(chunk_entries[_DOC_RELS])}
        _, chunk_body = _body_of(chunk_entries[_DOC_PART])

        cloned = []
        for element in chunk_body.iterchildren():
            if element.tag == qn("w:sectPr"):
                continue
            if element.findall(".//" + qn("w:numPr")):
                return False  # 编号列表交给慢路径，避免 numbering.xml id 冲突
            cloned.append(copy.deepcopy(element))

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
                    rid = new_rid()
                    rel_type = rel.get("Type")
                    if rel.get("TargetMode") == "External":
                        node_rel = etree.SubElement(rels_root, f"{{{_PKG_REL_NS}}}Relationship")
                        node_rel.set("Id", rid)
                        node_rel.set("Type", rel_type)
                        node_rel.set("Target", rel.get("Target"))
                        node_rel.set("TargetMode", "External")
                    else:
                        source_part = posixpath.normpath(posixpath.join("word", rel.get("Target")))
                        if source_part not in chunk_entries:
                            continue
                        blob = chunk_entries[source_part]
                        digest = hashlib.sha1(blob).hexdigest()
                        new_part = by_hash.get(digest)
                        if new_part is None:
                            new_part = unique_name(source_part)
                            base_entries[new_part] = blob
                            by_hash[digest] = new_part
                            ensure_content_type(chunk_entries, new_part)
                        node_rel = etree.SubElement(rels_root, f"{{{_PKG_REL_NS}}}Relationship")
                        node_rel.set("Id", rid)
                        node_rel.set("Type", rel_type)
                        node_rel.set(
                            "Target",
                            posixpath.relpath(new_part, "word"),
                        )
                    mapping[value] = rid

        body.append(_page_break_element())
        for element in cloned:
            _rewrite_rids(element, mapping)
            body.append(element)

    if section is not None:
        body.append(section)

    base_entries[_DOC_PART] = etree.tostring(
        root, xml_declaration=True, encoding="UTF-8", standalone=True
    )
    base_entries[_DOC_RELS] = etree.tostring(
        rels_root, xml_declaration=True, encoding="UTF-8", standalone=True
    )
    base_entries[_CONTENT_TYPES] = etree.tostring(
        ct_root, xml_declaration=True, encoding="UTF-8", standalone=True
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
