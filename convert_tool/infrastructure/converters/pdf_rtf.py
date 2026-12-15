"""PDF → RTF。

两条路径，按保真度降级：
1. **优先**：`pdf → docx`（现有最佳版面还原）→ 本机 WPS / Microsoft Office 另存 RTF（`wdFormatRTF=6`）。
   出来的 RTF 是完整文档：段落缩进、字体字号、表格都在。
2. **兜底**：没有 Office 时用内置 RTF 1.9 写出器，按行取文本（沿用字号、粗斜体、颜色、
   行距），同行的短标签（图内注记、表头）并成一段，`find_tables()` 结果经护栏筛选后输出
   `\\trowd` / `\\cellx` 表格，列宽取真实格宽。纸面与页边距按源页尺寸写入，**默认连续排版**
   （`CONVERT_PDF_RTF_PAGE_BREAKS=1` 可恢复按源页 `\\page` 硬分页——实测硬分页会把 34 页
   arXiv 样本撑到 63 页，连续排版 44 页且无近空白页）。

降级产物在 RTF 头部 `{\\*\\generator ...}` 里标注 `degraded=text-only`，调用方据此提示用户。
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import ConversionKey, FileFormat

from .contracts import ConversionContext
from .input_guard import guard_pdf


def _pymupdf():
    import pymupdf

    return pymupdf


# Word 的 wdFormatRTF
_WORD_FORMAT_RTF = 6


def _office_rtf(path: Path) -> str | None:
    """pdf → docx → 套件另存 RTF；套件不可用或失败返回 None（交给内置写出器）。"""
    from convert_tool.infrastructure.external.office_com import OfficeComRunner

    com = OfficeComRunner()
    if not com.supports(FileFormat("docx")):
        return None

    from .pdf import PdfToDocxConverter

    with tempfile.TemporaryDirectory(prefix="convert-rtf-") as raw:
        workdir = Path(raw)
        docx_path = workdir / "source.docx"
        rtf_path = workdir / "source.rtf"
        PdfToDocxConverter().convert(
            ConversionContext(
                key=ConversionKey(FileFormat("pdf"), FileFormat("rtf")),
                source_path=path,
                target_path=docx_path,
            )
        )
        if not docx_path.is_file() or docx_path.stat().st_size == 0:
            return None
        try:
            com.save_as(docx_path, rtf_path, "word", _WORD_FORMAT_RTF)
        except ConversionError:
            return None
        if not rtf_path.is_file() or rtf_path.stat().st_size == 0:
            return None
        return rtf_path.read_text(encoding="latin-1", errors="replace")


def _rtf_escape(text: str) -> str:
    out: list[str] = []
    for char in text:
        if char in "\\{}":
            out.append("\\" + char)
        elif char == "\n":
            out.append(r"\\par ")
        elif ord(char) < 128:
            out.append(char)
        else:
            # RTF 用 \uN? 表示非 ASCII，N 是按 16 位有符号数解释的码位
            code = ord(char)
            if code > 0xFFFF:
                offset = code - 0x10000
                high = 0xD800 + (offset >> 10)
                low = 0xDC00 + (offset & 0x3FF)
                out.append(f"\\u{high - 65536 if high > 32767 else high}?")
                out.append(f"\\u{low - 65536 if low > 32767 else low}?")
            else:
                out.append(f"\\u{code - 65536 if code > 32767 else code}?")
    return "".join(out)


def _color_table(colors: set[str]) -> str:
    if not colors:
        return ""
    entries = [r"\red255\green255\blue255"]  # 索引 1 固定留白
    for value in sorted(colors):
        rgb = value.lstrip("#")
        entries.append(rf"\red{int(rgb[0:2], 16)}\green{int(rgb[2:4], 16)}\blue{int(rgb[4:6], 16)}")
    return r"{\colortbl ;" + "".join(entry + ";" for entry in entries) + "}"


# 结构检测（`find_tables`）在插图、多栏版面上会误判出「表格」，靠下面三条把它挡在门外。
_MAX_COLUMNS = 10
_MAX_CELL_CHARS = 80
_MIN_TABLE_WIDTH = 120.0
# 页边距（twips）：0.5 英寸。源 PDF 常用 1 英寸，收窄后文本行更宽、页数更省
_PAGE_MARGIN_TWIPS = 720
# 同一行可合并的最大标签长度（图注/表头都是短串；正文段落远超这个值）
_LABEL_MAX_CHARS = 20


def _twips(points: float) -> int:
    return max(1, int(round(points * 20)))


def _table_rows(table) -> list[list[str]] | None:
    """取表格文本；含合并单元格的表返回 None（RTF 的 \\clmgf/\\clmrg 需要成对改写，
    算错会让整张表错行，这时按段落落版更稳）。"""
    try:
        rows = table.extract()
    except Exception:
        return None
    if not rows or len(rows) < 2:
        return None
    width = max(len(row) for row in rows)
    if width < 2 or width > _MAX_COLUMNS:
        return None
    if any(len(row) != width for row in rows):
        return None
    if any(cell is None for cell in table.cells):
        return None
    text_rows = [
        ["" if cell is None else str(cell).replace("\n", " ").strip() for cell in row]
        for row in rows
    ]
    # 结构检测会在「多面板插图 / 多栏正文」上误判出表：真表格的单元格是短标签，
    # 一旦出现长段文字或大量空格，宁可当段落排也不排成格子。
    lengths = [len(cell) for row in text_rows for cell in row]
    if max(lengths) > _MAX_CELL_CHARS:
        return None
    if sum(1 for value in lengths if value == 0) > len(lengths) * 0.6:
        return None
    return text_rows


def _table_rtf(table, rows: list[list[str]]) -> str:
    """把表格转成 RTF 行（`\\trowd` + `\\cellx`）。列宽取真实格宽，不按字数估。"""
    count = len(rows[0])
    left = float(table.bbox[0])
    edges: list[float] = []
    for column in range(count):
        rights = [
            float(cell[2])
            for index, cell in enumerate(table.cells)
            if cell is not None and index % count == column
        ]
        edges.append(max(rights) if rights else left)
    borders = r"\clvertalc\clbrdrt\brdrs\brdrw10 \clbrdrl\brdrs\brdrw10 \clbrdrb\brdrs\brdrw10 \clbrdrr\brdrs\brdrw10"
    definition = r"\trowd\trgaph108\trleft0 " + "".join(
        borders + rf"\cellx{_twips(edge - left)}" for edge in edges
    )
    body: list[str] = []
    for row in rows:
        body.append(definition)
        for text in row:
            body.append(r"\pard\intbl\fs20 " + _rtf_escape(text) + r"\cell")
        body.append(r"\row")
    body.append(r"\pard ")
    return "\n".join(body)


def _page_elements(page) -> list[dict[str, Any]]:
    """把一页拆成「文本行 / 表格」元素，按 y 排；落在表格内的人行不再重复输出。"""
    tables = []
    try:
        found = page.find_tables()
    except Exception:
        found = None
    for table in getattr(found, "tables", []) or []:
        bbox = tuple(float(value) for value in table.bbox)
        if bbox[2] - bbox[0] < _MIN_TABLE_WIDTH or bbox[3] - bbox[1] < 20:
            continue
        rows = _table_rows(table)
        if rows is None:
            continue
        tables.append({"kind": "table", "bbox": bbox, "rows": rows, "table": table})

    def inside_table(x: float, y: float) -> bool:
        return any(
            item["bbox"][0] <= x <= item["bbox"][2] and item["bbox"][1] <= y <= item["bbox"][3]
            for item in tables
        )

    elements: list[dict[str, Any]] = list(tables)
    for block in page.get_text("dict").get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            parts: list[str] = []
            size = 0.0
            bold = italic = False
            color = "#000000"
            for span in line.get("spans", []):
                text = span.get("text", "")
                if not text:
                    continue
                parts.append(text)
                size = max(size, float(span.get("size", 10.0)))
                flags = int(span.get("flags", 0))
                bold = bold or bool(flags & 16)
                italic = italic or bool(flags & 2)
                raw = span.get("color", 0)
                if isinstance(raw, int):
                    color = f"#{raw & 0xFFFFFF:06x}"
            text = "".join(parts).strip()
            if not text:
                continue
            bbox = tuple(float(value) for value in line.get("bbox", (0, 0, 0, 0)))
            center_x = (bbox[0] + bbox[2]) / 2
            center_y = (bbox[1] + bbox[3]) / 2
            if inside_table(center_x, center_y):
                continue
            elements.append(
                {
                    "kind": "line",
                    "bbox": bbox,
                    "text": text,
                    "size": size,
                    "bold": bold,
                    "italic": italic,
                    "color": color,
                }
            )
    elements.sort(key=lambda item: (round(item["bbox"][1], 1), item["bbox"][0]))
    elements = _merge_label_rows(elements)
    _assign_line_pitch(elements)
    return elements


def _merge_label_rows(elements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把同一行上的短标签并成一段（图内注记、多列表头）。

    图里的标签是并排的短串，逐行排版会把它们竖着摊满整页（arXiv 样本实测：
    单页 pitch 合计 967–1291 pt，而源页文字只占 677 pt）。只有**同一 y 且每段都很短**
    时才合并，正常的双栏正文（每段几十字）不会被并成一行，栏级阅读顺序保持不变。
    """
    merged: list[dict[str, Any]] = []
    for element in elements:
        if element["kind"] != "line":
            merged.append(element)
            continue
        previous = merged[-1] if merged else None
        if (
            previous is not None
            and previous["kind"] == "line"
            and abs(previous["bbox"][1] - element["bbox"][1])
            <= max(2.0, min(previous["size"], element["size"]) * 0.4)
            and len(previous["text"]) <= _LABEL_MAX_CHARS
            and len(element["text"]) <= _LABEL_MAX_CHARS
        ):
            previous["text"] = previous["text"] + "    " + element["text"]
            previous["bbox"] = (
                previous["bbox"][0],
                min(previous["bbox"][1], element["bbox"][1]),
                max(previous["bbox"][2], element["bbox"][2]),
                max(previous["bbox"][3], element["bbox"][3]),
            )
            previous["size"] = max(previous["size"], element["size"])
            continue
        merged.append(element)
    return merged


def _assign_line_pitch(elements: list[dict[str, Any]]) -> None:
    """按「下一行的 y 差」定每行的精确行距。

    整页统一 1.2 倍行距会把图内 5 pt 的小标签排成 12 pt，一页插图就撑成三四页
    （arXiv 样本实测 34 页 → 71 页）。这里用相邻行的真实间距，并夹在
    [1.05 × 字号, 2.5 × 字号] 之间，避免把图注行压到截字。
    """
    lines = [item for item in elements if item["kind"] == "line"]
    for index, item in enumerate(lines):
        size = max(float(item["size"]), 1.0)
        if index + 1 < len(lines):
            gap = float(lines[index + 1]["bbox"][1]) - float(item["bbox"][1])
        else:
            gap = size * 1.2
        item["pitch"] = min(max(gap, size * 1.05), size * 2.5)


def _fallback_rtf(path: Path, context: ConversionContext) -> str:
    """内置写出器：按页取行与表格，保留字号 / 粗体 / 斜体 / 颜色 / 行距。"""
    pymupdf = _pymupdf()
    from .pdf import _ensure_decryptable

    document = pymupdf.open(path)
    colors: set[str] = set()
    pages: list[list[dict[str, Any]]] = []
    paper = (612.0, 792.0)
    try:
        _ensure_decryptable(document)
        if document.page_count == 0:
            raise ConversionError("PDF 中没有可导出的页面")
        total = document.page_count
        paper = (float(document[0].rect.width), float(document[0].rect.height))
        for index, page in enumerate(document):
            context.abort_if_requested()
            elements = _page_elements(page)
            for element in elements:
                if element["kind"] == "line":
                    colors.add(element["color"])
            pages.append(elements)
            context.progress((index + 1) * 100 / total)
    finally:
        document.close()

    if not any(pages):
        raise ConversionError(
            "该 PDF 没有文本层（疑似扫描件）；请先做 OCR，或改用「PDF → 图片」导出"
        )

    ordered = sorted(colors)
    page_setup = (
        rf"\paperw{_twips(paper[0])}\paperh{_twips(paper[1])}"
        rf"\margl{_PAGE_MARGIN_TWIPS}\margr{_PAGE_MARGIN_TWIPS}"
        rf"\margt{_PAGE_MARGIN_TWIPS}\margb{_PAGE_MARGIN_TWIPS}"
    )
    header = (
        r"{\rtf1\ansi\deff0\uc1"
        + page_setup
        + r"{\fonttbl{\f0\fnil\fcharset134 Microsoft YaHei;}{\f1\fnil\fcharset0 Calibri;}}"
        + _color_table(colors)
        + "\n"
        + r"{\*\generator convert_tool (degraded=text-only);}"
    )
    hard_breaks = os.environ.get("CONVERT_PDF_RTF_PAGE_BREAKS", "").strip() not in (
        "",
        "0",
        "false",
    )
    body: list[str] = []
    for page_index, elements in enumerate(pages):
        if page_index and hard_breaks:
            body.append(r"\page ")
        for element in elements:
            if element["kind"] == "table":
                body.append(_table_rtf(element["table"], element["rows"]))
                continue
            size_half_points = max(2, round(element["size"] * 2))
            color_index = 2 + ordered.index(element["color"]) if ordered else 0
            style = [
                rf"\fs{size_half_points}",
                rf"\cf{color_index}",
                rf"\sl{_twips(float(element.get('pitch', element['size'] * 1.2)))}\slmult0",
            ]
            if element["bold"]:
                style.append(r"\b")
            if element["italic"]:
                style.append(r"\i")
            body.append(r"{\pard " + "".join(style) + " " + _rtf_escape(element["text"]) + r"\par}")
    return header + "\n" + "\n".join(body) + "\n}\n"


class PdfToRtfConverter:
    @guard_pdf
    def convert(self, context: ConversionContext) -> None:
        context.abort_if_requested()
        rtf = _office_rtf(context.source_path)
        if rtf is None:
            rtf = _fallback_rtf(context.source_path, context)
        context.abort_if_requested()
        # RTF 是 7 位字节流，非 ASCII 已在 \uN? 里编码，故按 latin-1 落盘
        context.target_path.write_text(rtf, encoding="latin-1", errors="replace")
