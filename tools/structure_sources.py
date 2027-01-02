"""P1-07 结构评测：三方结构化提取适配器（Acrobat / Docling / MinerU）与本工程侧结构预测。

本模块只负责两件事：
1. 把三个来源的原生输出（Acrobat 导出的 .docx、Docling 文档对象、MinerU flash 档 markdown）
   规范化成统一的 `SourceDoc`（按文档顺序的 `SourceItem(role, level, text)` + 表格单元格文本）；
2. 在切片 PDF 上运行本工程的结构链路（P1-04 版面 → P1-06 标题/列表 → 段落分组 → `_detect_tables`），
   得到可供 `tools.eval_structure` 对齐评分的预测载荷。

外部模型（docling / mineru）只装在开发机用于采集伪真值，不属于 `convert_tool` 的发行依赖；
`predict_clip` 只用到本仓库 `convert_tool` 与 PyMuPDF。

采集子命令（供 `tools.eval_structure --collect` 调度，也可手工分片并行）：

    py -3.12 -m tools.structure_sources acrobat --work-dir <dir>
    py -3.12 -m tools.structure_sources docling --work-dir <dir> --shard 0/4
    py -3.12 -m tools.structure_sources mineru --work-dir <dir> --shard 0/3
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tools.eval_table_cer import informative_cell

ROLE_BODY = "body"
ROLE_HEADING = "heading"
ROLE_LIST = "list"

# Acrobat 单份切片导出超时（秒）：重图 arXiv 切片实测 99s，仍超时的按失败记录并重置 Acrobat 进程
ACROBAT_TIMEOUT_S = 300

# Docling 的 label 名称（小写）→ 统一角色
_DOCLING_ROLES: dict[str, str] = {
    "section_header": ROLE_HEADING,
    "title": ROLE_HEADING,
    "list_item": ROLE_LIST,
    "text": ROLE_BODY,
    "paragraph": ROLE_BODY,
}

_HEADING_STYLE_RE = re.compile(r"^(?:heading|标题)\s*(\d+)$", re.IGNORECASE)
_MD_LIST_RE = re.compile(r"^\s*(?:[-*+•·▪◦]|\d{1,3}[.)、])\s+")
_MD_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)*\|?\s*$")
_PAGE_MARKER_RE = re.compile(r"^\s*<!--\s*page\s+\d+\s+of\s+\d+\s*-->\s*$")


def compact(text: str) -> str:
    """与 `tools.eval_paragraphs._norm_compact` 同款紧凑文本：NFKC + 去全部空白 + 去软连字符。"""
    normalized = unicodedata.normalize("NFKC", text)
    return "".join(ch for ch in normalized if not ch.isspace() and ch != "\u00ad")


_TABLE_DASH_TRANS = str.maketrans(
    {
        "\u2010": "-",  # hyphen
        "\u2011": "-",  # non-breaking hyphen
        "\u2012": "-",  # figure dash
        "\u2013": "-",  # en dash
        "\u2014": "-",  # em dash
        "\u2015": "-",  # horizontal bar
        "\u2212": "-",  # minus sign
        "\ufe58": "-",
        "\ufe63": "-",
        "\uff0d": "-",
    }
)


def normalize_cell(text: str) -> str:
    """表格单元格比较用规范化：紧凑文本并把各类连字符/负号统一为 ASCII '-'。

    文本层 PDF 常把负号排成 U+2212，而 Acrobat/Docling 导出为 ASCII '-'；
    两者语义相同，不做统一会让同一数值在 GT 中重复计数或漏配。
    """
    return compact(text).translate(_TABLE_DASH_TRANS)


@dataclass(frozen=True)
class SourceItem:
    role: str
    text: str
    level: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {"role": self.role, "level": self.level, "text": self.text}


@dataclass
class SourceDoc:
    items: list[SourceItem] = field(default_factory=list)
    table_cells: list[str] = field(default_factory=list)


def source_doc_to_dict(doc: SourceDoc) -> dict[str, Any]:
    return {
        "items": [item.to_dict() for item in doc.items],
        "table_cells": list(doc.table_cells),
    }


def source_doc_from_dict(payload: dict[str, Any]) -> SourceDoc:
    if payload.get("ok") is False:
        raise ValueError(f"采集失败记录：{payload.get('error', '')}")
    return SourceDoc(
        items=[
            SourceItem(
                role=str(item.get("role", ROLE_BODY)),
                text=str(item.get("text", "")),
                level=int(item.get("level", 0) or 0),
            )
            for item in payload.get("items", [])
        ],
        table_cells=[str(cell) for cell in payload.get("table_cells", [])],
    )


# ---------------------------------------------------------------------------
# Acrobat（PDF → Word 导出件）
# ---------------------------------------------------------------------------


def _text_without_textboxes(element: Any, qn: Any) -> str:
    """拼接元素内 `w:t` 文本，跳过嵌在 `w:txbxContent`（文本框）里的文本。"""
    parts: list[str] = []
    for node in element.iter(qn("w:t")):
        parent = node.getparent()
        in_textbox = False
        while parent is not None and parent is not element:
            if parent.tag == qn("w:txbxContent"):
                in_textbox = True
                break
            parent = parent.getparent()
        if not in_textbox:
            parts.append(node.text or "")
    return "".join(parts)


def parse_acrobat_docx(path: Path) -> SourceDoc:
    """解析 Acrobat 导出的 .docx：段落样式 / numPr 决定标题与列表，顶层表格收集单元格。"""
    import docx
    from docx.oxml.ns import qn

    document = docx.Document(str(path))
    body = document.element.body
    doc = SourceDoc()
    for child in body.iterchildren():
        if child.tag == qn("w:p"):
            nc = compact(_text_without_textboxes(child, qn))
            if len(nc) < 3:
                continue
            style = ""
            is_list = False
            ppr = child.find(qn("w:pPr"))
            if ppr is not None:
                style_el = ppr.find(qn("w:pStyle"))
                if style_el is not None:
                    style = str(style_el.get(qn("w:val")) or "")
                is_list = ppr.find(qn("w:numPr")) is not None
            match = _HEADING_STYLE_RE.match(style)
            if match:
                doc.items.append(SourceItem(ROLE_HEADING, nc, int(match.group(1))))
            elif style in ("Title", "标题"):
                doc.items.append(SourceItem(ROLE_HEADING, nc, 1))
            elif is_list:
                doc.items.append(SourceItem(ROLE_LIST, nc, 0))
            else:
                doc.items.append(SourceItem(ROLE_BODY, nc, 0))
        elif child.tag == qn("w:tbl"):
            for row in child.findall(qn("w:tr")):
                for cell in row.findall(qn("w:tc")):
                    cell_text = "".join(
                        _text_without_textboxes(p, qn) for p in cell.iter(qn("w:p"))
                    )
                    nc = compact(cell_text)
                    if informative_cell(nc):
                        doc.table_cells.append(nc)
    return doc


# ---------------------------------------------------------------------------
# Docling
# ---------------------------------------------------------------------------


def docling_role(label_name: str, level: int | None) -> tuple[str, int] | None:
    """Docling 的 label 名称（小写）→ (role, level)；不参与结构投票的 label 返回 None。"""
    role = _DOCLING_ROLES.get(label_name)
    if role is None:
        return None
    if role == ROLE_HEADING:
        lvl = int(level or 0)
        return role, max(1, lvl)
    return role, 0


def docling_source_payload(document: Any) -> dict[str, Any]:
    """把 Docling 的 `DoclingDocument` 压成紧凑载荷（items 按文档顺序 + 表格单元格）。"""
    items: list[dict[str, Any]] = []
    cells: list[str] = []
    for item, level in document.iterate_items():
        label = getattr(item, "label", None)
        name = str(getattr(label, "name", label) or "").lower()
        if name == "table":
            data = getattr(item, "data", None)
            for cell in getattr(data, "table_cells", None) or []:
                nc = compact(str(getattr(cell, "text", "") or ""))
                if informative_cell(nc):
                    cells.append(nc)
            continue
        mapped = docling_role(name, level)
        if mapped is None:
            continue
        nc = compact(str(getattr(item, "text", "") or ""))
        if len(nc) < 3:
            continue
        items.append({"role": mapped[0], "level": mapped[1], "text": nc})
    return {"items": items, "table_cells": cells}


def _docling_convert(clip_pdf: Path) -> dict[str, Any]:
    os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    options = PdfPipelineOptions()
    options.do_ocr = False
    options.do_table_structure = True
    converter = DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)}
    )
    result = converter.convert(str(clip_pdf))
    return docling_source_payload(result.document)


# ---------------------------------------------------------------------------
# MinerU（flash 档本地 markdown）
# ---------------------------------------------------------------------------


def _clean_inline_markdown(text: str) -> str:
    text = html.unescape(text)
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"</?(?:sup|sub|u|span|small)[^>]*>", "", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("**", "").replace("__", "").replace("`", "")
    text = re.sub(r"\\([\\`*_{}\[\]()#+\-.!|])", r"\1", text)
    return text


def _is_image_placeholder(text: str) -> bool:
    """MinerU 图片块占位（`![Image block](doc:...)` / `image content`）不能当正文。"""
    lowered = text.lower()
    return not lowered or lowered in {"imagecontent", "image", "table"}


def _split_markdown_blocks(markdown: str) -> list[list[str]]:
    blocks: list[list[str]] = []
    current: list[str] = []
    for raw_line in markdown.splitlines():
        line = raw_line.rstrip()
        if _PAGE_MARKER_RE.match(line) or not line.strip():
            if current:
                blocks.append(current)
                current = []
            continue
        current.append(line)
    if current:
        blocks.append(current)
    return blocks


def _parse_markdown_table(lines: Sequence[str], cells_out: list[str]) -> None:
    for line in lines:
        stripped = line.strip()
        if _MD_TABLE_SEP_RE.match(stripped):
            continue
        row = stripped
        if row.startswith("|"):
            row = row[1:]
        if row.endswith("|"):
            row = row[:-1]
        for raw_cell in row.split("|"):
            nc = compact(_clean_inline_markdown(raw_cell))
            if informative_cell(nc):
                cells_out.append(nc)


def parse_mineru_markdown(markdown: str) -> SourceDoc:
    """解析 MinerU flash 档 markdown：`#` 标题、`|` 管道表格、列表标记与正文块。"""
    doc = SourceDoc()
    for block in _split_markdown_blocks(markdown):
        first = block[0].strip()
        if first.startswith("<table"):
            # 极少数 HTML 表格块：把 <td>/<th> 文本拆出来当单元格
            for raw_cell in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", "\n".join(block), re.S):
                nc = compact(_clean_inline_markdown(raw_cell))
                if informative_cell(nc):
                    doc.table_cells.append(nc)
            continue
        if first.startswith("![") and len(block) == 1:
            continue
        if first.startswith("<small") or first.startswith("<div") and "footnote" in first:
            continue
        heading = re.match(r"^(#{1,6})\s*(.*)$", first)
        if heading and len(block) == 1:
            nc = compact(_clean_inline_markdown(heading.group(2)))
            if len(nc) >= 2 and not _is_image_placeholder(nc):
                doc.items.append(SourceItem(ROLE_HEADING, nc, len(heading.group(1))))
            continue
        if all(line.strip().startswith("|") for line in block):
            _parse_markdown_table(block, doc.table_cells)
            continue
        list_lines = [line for line in block if _MD_LIST_RE.match(line)]
        if list_lines and len(list_lines) == len([ln for ln in block if ln.strip()]):
            for line in list_lines:
                nc = compact(_clean_inline_markdown(_MD_LIST_RE.sub("", line, count=1)))
                if len(nc) >= 2:
                    doc.items.append(SourceItem(ROLE_LIST, nc, 0))
            continue
        joined = " ".join(line.strip() for line in block)
        nc = compact(_clean_inline_markdown(joined))
        if len(nc) >= 3 and not _is_image_placeholder(nc):
            doc.items.append(SourceItem(ROLE_BODY, nc, 0))
    return doc


def _find_mineru_executable() -> Path:
    found = shutil.which("mineru")
    if found:
        return Path(found)
    appdata = os.environ.get("APPDATA")
    if appdata:
        candidate = Path(appdata) / "Python" / "Python312" / "Scripts" / "mineru.exe"
        if candidate.is_file():
            return candidate
    raise FileNotFoundError("未找到 mineru 可执行文件")


def _mineru_convert(clip_pdf: Path) -> SourceDoc:
    executable = _find_mineru_executable()
    env = dict(os.environ)
    env["PYTHONNOUSERSITE"] = ""
    with tempfile.TemporaryDirectory(prefix="mineru-flash-") as folder:
        out_md = Path(folder) / "out.md"
        completed = subprocess.run(
            [
                str(executable),
                "parse",
                str(clip_pdf),
                "--tier",
                "flash",
                "--pages",
                "all",
                "-o",
                str(out_md),
                "--wait",
                "300",
            ],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=600,
            env=env,
            check=False,
        )
        if completed.returncode != 0 or not out_md.is_file():
            detail = (completed.stderr or completed.stdout or "").strip()[-400:]
            raise RuntimeError(f"mineru 退出码 {completed.returncode}：{detail}")
        return parse_mineru_markdown(out_md.read_text(encoding="utf-8", errors="replace"))


# ---------------------------------------------------------------------------
# 本工程侧预测（P1-04 版面 → P1-06 标题/列表 → 段落分组 → 表格单元格）
# ---------------------------------------------------------------------------


def _open_layout(
    pdf_path: Path, page_indices: Sequence[int]
) -> tuple[Any, list[Any], list[Any], tuple[Any, ...]]:
    """打开 PDF 并对切片页跑 P1-04 版面；返回 (打开的文档, 版面页, 原始页对象, 切片内大纲)。"""
    import pymupdf

    from convert_tool.infrastructure.converters.fidelity import profiler as page_profiler
    from convert_tool.infrastructure.document_ir import extract_page_layout
    from convert_tool.infrastructure.document_ir.headings_lists import outline_items_from_toc
    from convert_tool.infrastructure.document_ir.model import PageKind
    from convert_tool.infrastructure.document_ir.regions import _repeated_band_map
    from tools.eval_regions import _extract_lines

    document = pymupdf.open(str(pdf_path))
    try:
        outline_all = outline_items_from_toc(document.get_toc(simple=False) or ())
        page_map = {int(pno): idx for idx, pno in enumerate(page_indices)}
        outline = tuple(
            type(item)(
                level=item.level,
                title=item.title,
                page_index=page_map[item.page_index],
                y=item.y,
            )
            for item in outline_all
            if item.page_index in page_map
        )
        prepared = {idx: _extract_lines(document[int(pno)]) for idx, pno in enumerate(page_indices)}
        repeated = _repeated_band_map([prepared[i] for i in sorted(prepared)])
        pages: list[Any] = []
        raw_objs: list[Any] = []
        for idx, pno in enumerate(page_indices):
            pobj = document[int(pno)]
            raw_objs.append(pobj)
            profile = page_profiler._profile_page(pobj, int(pno))
            pages.append(
                extract_page_layout(
                    pobj,
                    int(pno),
                    repeated_bands=repeated,
                    page_kind=PageKind(profile.kind.value),
                    prepared_lines=prepared[idx],
                )
            )
        return document, pages, raw_objs, outline
    except Exception:
        document.close()
        raise


def pool_clip(pdf_path: Path, page_indices: Sequence[int]) -> list[dict[str, Any]]:
    """只取行池（P1-04 版面文字区域行），供伪真值构锚定行身份。"""
    document, pages, _raw, _outline = _open_layout(pdf_path, page_indices)
    try:
        return pool_from_pages(pages)
    finally:
        document.close()


POOL_REGION_TYPES = ("body", "list", "title")
PARA_REGION_TYPES = ("body", "list")


def pool_from_pages(pages: Sequence[Any]) -> list[dict[str, Any]]:
    """行池：P1-04 判为 BODY/LIST/TITLE 的区域里的源行（紧凑文本 + 区域序号）。"""
    result: list[dict[str, Any]] = []
    for page in pages:
        lines: list[str] = []
        regions: list[int] = []
        region_no = 0
        for region in page.regions:
            rtype = region.type.value
            if rtype not in POOL_REGION_TYPES:
                continue
            for line in region.lines:
                lines.append(compact(line.text))
                regions.append(region_no)
            region_no += 1
        result.append({"lines": lines, "regions": regions})
    return result


def _detect_tables_cells(page_obj: Any) -> list[str]:
    """本工程“表格单元格”预测：PyMuPDF `find_tables()` 线框策略（生产 `_detect_tables` 的首选策略）。

    不启用无框文本对齐回退：该回退在双栏论文页会把正文列切成成百上千条碎片假表
    （开发机实测 arXiv 页 873 个“单元格”），会把表格结构指标变成检测噪声对比，
    不作为结构评测口径（已记入失败台账）。单元格内换行按行拆成子格。
    """
    cells: list[str] = []
    try:
        tables = page_obj.find_tables().tables
    except Exception:
        return cells
    for table in tables:
        try:
            rows = table.extract()
        except Exception:
            continue
        for raw_row in rows:
            for raw in raw_row or ():
                if not raw:
                    continue
                for piece in str(raw).splitlines():
                    nc = compact(piece)
                    if informative_cell(nc):
                        cells.append(nc)
    return cells


def predict_clip(pdf_path: Path, page_indices: Sequence[int]) -> dict[str, Any]:
    """本工程结构链路在切片上的预测：每页行池的角色/层级/段落切点 + 表格单元格。"""
    from convert_tool.infrastructure.document_ir import (
        build_structure_context,
        classify_page_headings_lists,
        group_line_indices,
    )
    from convert_tool.infrastructure.document_ir.model import Paragraph, ParagraphRole
    from tools.eval_paragraphs import _region_role

    document, pages, raw_objs, outline = _open_layout(pdf_path, page_indices)
    try:
        pool = pool_from_pages(pages)
        roles = [["body"] * len(pg["lines"]) for pg in pool]
        levels = [[0] * len(pg["lines"]) for pg in pool]
        slot: dict[int, tuple[int, int]] = {}
        for pi, page in enumerate(pages):
            flat_idx = 0
            for region in page.regions:
                if region.type.value not in POOL_REGION_TYPES:
                    continue
                for line in region.lines:
                    slot[id(line)] = (pi, flat_idx)
                    flat_idx += 1

        context = build_structure_context(pages, outline=outline)
        classified = [classify_page_headings_lists(page, context=context) for page in pages]
        for cls_page in classified:
            for region in cls_page.regions:
                block = region.block
                if not isinstance(block, Paragraph):
                    continue
                if block.role is ParagraphRole.HEADING:
                    role, level = ROLE_HEADING, int(block.level)
                elif block.role is ParagraphRole.LIST_ITEM:
                    role, level = ROLE_LIST, int(block.list_level)
                elif block.role is ParagraphRole.BODY:
                    role, level = ROLE_BODY, 0
                else:
                    continue
                for line in region.lines:
                    loc = slot.get(id(line))
                    if loc is None:
                        continue
                    roles[loc[0]][loc[1]] = role
                    levels[loc[0]][loc[1]] = level

        page_out: list[dict[str, Any]] = []
        for pi, page in enumerate(pages):
            breaks: list[int] = []
            for region in page.regions:
                if region.type.value not in PARA_REGION_TYPES or not region.lines:
                    continue
                local_role = _region_role(region.type)
                groups = group_line_indices(list(region.lines), role=local_role)
                for group in groups[:-1]:
                    if not group:
                        continue
                    loc = slot.get(id(region.lines[max(group)]))
                    if loc is not None:
                        breaks.append(loc[1])
            table_cells: list[str] = []
            try:
                table_cells = _detect_tables_cells(raw_objs[pi])
            except Exception:
                table_cells = []
            page_out.append(
                {
                    "lines": pool[pi]["lines"],
                    "regions": pool[pi]["regions"],
                    "roles": roles[pi],
                    "levels": levels[pi],
                    "breaks": sorted(set(breaks)),
                    "table_cells": table_cells,
                }
            )
        return {"pages": page_out}
    finally:
        document.close()


# ---------------------------------------------------------------------------
# 采集 worker（分片）
# ---------------------------------------------------------------------------


def _load_manifest(work_dir: Path) -> dict[str, Any]:
    return json.loads((work_dir / "manifest.json").read_text(encoding="utf-8"))


def _write_json_atomic(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _shard_items(work_dir: Path, shard: str) -> list[dict[str, Any]]:
    k_text, n_text = shard.split("/")
    k, n = int(k_text), int(n_text)
    manifest = _load_manifest(work_dir)
    return [item for item in manifest["items"] if item.get("clip") and int(item["index"]) % n == k]


def _run_shard(source: str, work_dir: Path, shard: str) -> int:
    """source ∈ {acrobat, docling, mineru}；每个切片写 `<source>/<index:03d>.json`，存在即跳过。"""
    out_dir = work_dir / source
    out_dir.mkdir(parents=True, exist_ok=True)
    items = _shard_items(work_dir, shard)
    total = len(items)
    failures = 0
    session_cm: Any
    if source == "acrobat":
        from tools.acrobat_export import acrobat_session, export_pdf_to_docx

        session_cm = acrobat_session()
    else:
        from contextlib import nullcontext

        session_cm = nullcontext()
    with session_cm:
        for pos, item in enumerate(items, start=1):
            index = int(item["index"])
            target = out_dir / f"{index:03d}.json"
            if target.exists():
                continue
            clip = work_dir / str(item["clip"])
            started = time.perf_counter()
            try:
                if source == "acrobat":
                    with tempfile.TemporaryDirectory(prefix="p107-acro-") as folder:
                        docx_path = Path(folder) / "out.docx"
                        export_pdf_to_docx(clip, docx_path, timeout=ACROBAT_TIMEOUT_S)
                        doc = parse_acrobat_docx(docx_path)
                elif source == "docling":
                    payload = _docling_convert(clip)
                    doc = SourceDoc(
                        items=[
                            SourceItem(i["role"], i["text"], int(i["level"]))
                            for i in payload["items"]
                        ],
                        table_cells=list(payload["table_cells"]),
                    )
                elif source == "mineru":
                    doc = _mineru_convert(clip)
                else:
                    raise ValueError(f"未知 source：{source}")
                payload = {"ok": True, "source": source, "index": index}
                payload.update(source_doc_to_dict(doc))
                payload["elapsed_s"] = round(time.perf_counter() - started, 2)
            except Exception as error:  # noqa: BLE001 - 采集失败要落盘成记录而不是中断整片
                failures += 1
                payload = {
                    "ok": False,
                    "source": source,
                    "index": index,
                    "error": f"{type(error).__name__}: {error}"[:500],
                    "elapsed_s": round(time.perf_counter() - started, 2),
                }
                if source == "acrobat":
                    # 导出超时/失败后 Acrobat 可能停在半转换状态，不重置会让后续切片全部超时
                    from tools.acrobat_export import acrobat_pids, stop_acrobat_pids

                    try:
                        stop_acrobat_pids(acrobat_pids())
                    except Exception:  # noqa: BLE001 - 清理失败不掩盖原始错误
                        pass
            _write_json_atomic(target, payload)
            print(
                f"[{source} {shard}] {pos}/{total} idx={index} ok={payload['ok']} "
                f"{payload['elapsed_s']}s items={len(payload.get('items', []))} "
                f"cells={len(payload.get('table_cells', []))}",
                flush=True,
            )
    print(f"[{source} {shard}] done total={total} failures={failures}", flush=True)
    return 0 if failures == 0 else 2


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", choices=("acrobat", "docling", "mineru"))
    parser.add_argument("--work-dir", required=True, type=Path)
    parser.add_argument("--shard", default="0/1", help="分片 k/n：只处理 index %% n == k 的切片")
    args = parser.parse_args(argv)
    return _run_shard(args.source, args.work_dir, args.shard)


if __name__ == "__main__":
    raise SystemExit(main())
