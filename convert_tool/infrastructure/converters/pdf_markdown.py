"""PDF → Markdown：按阅读顺序输出段落，尽量保留标题、列表与表格结构。"""

from __future__ import annotations

from collections import Counter

from convert_tool.domain.exceptions import ConversionError
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

from .contracts import ConversionContext, ScannedPdfFallback
from .input_guard import guard_pdf
from .pdf_images import page_image_elements
from .reading_order import order_blocks
from .text_layer import has_usable_text_layer

_pymupdf = load_pymupdf

# 标题判定：字号达到正文的相应倍数即视为对应级别。
_H1_RATIO = 1.5
_H2_RATIO = 1.25
_H3_RATIO = 1.1

_BULLET_PREFIXES = ("•", "·", "▪", "◦", "-", "—", "*")


def _escape_cell(value: str | None) -> str:
    text = (value or "").replace("\n", " ").strip()
    return text.replace("|", "\\|")


def _table_to_markdown(rows: list[list[str | None]]) -> str:
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    cells = [[_escape_cell(cell) for cell in row] + [""] * (width - len(row)) for row in rows]
    header, *body = cells
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join("---" for _ in range(width)) + " |",
    ]
    lines.extend("| " + " | ".join(row) + " |" for row in body)
    return "\n".join(lines)


def _body_font_size(document) -> float:
    sizes: Counter[float] = Counter()
    for page in document:
        for block in page.get_text("dict")["blocks"]:
            if block.get("type") != 0:
                continue
            for line in block["lines"]:
                for span in line["spans"]:
                    if span["text"].strip():
                        sizes[round(span["size"], 1)] += len(span["text"])
    if not sizes:
        return 12.0
    return sizes.most_common(1)[0][0]


def _heading_level(size: float, body: float) -> int:
    if body <= 0:
        return 0
    ratio = size / body
    if ratio >= _H1_RATIO:
        return 1
    if ratio >= _H2_RATIO:
        return 2
    if ratio >= _H3_RATIO:
        return 3
    return 0


def _format_line(text: str) -> str:
    stripped = text.strip()
    if not stripped:
        return ""
    if stripped.startswith(_BULLET_PREFIXES):
        mark = stripped[0]
        return f"- {stripped[len(mark) :].strip()}"
    return stripped


def _overlaps(bbox, others) -> bool:
    x0, y0, x1, y1 = bbox
    for ox0, oy0, ox1, oy1 in others:
        if x0 < ox1 and ox0 < x1 and y0 < oy1 and oy0 < y1:
            return True
    return False


def _page_to_markdown(page, body: float) -> str:
    parts: list[str] = []
    tables = page.find_tables()
    table_rects = [table.bbox for table in tables.tables]
    table_elements: list[dict] = []
    for table in tables.tables:
        markdown = _table_to_markdown(table.extract())
        if markdown:
            table_elements.append(
                {
                    "bbox": table.bbox,
                    "spans": [],
                    "spanning": True,
                    "table_markdown": markdown,
                }
            )

    blocks = [
        block
        for block in page.get_text("dict")["blocks"]
        if block.get("type") == 0 and not _overlaps(block["bbox"], table_rects)
    ]
    # 同一行可能把左右栏合成一个 block，因此降到 line 级做阅读顺序排序。
    line_elements = [
        {
            "bbox": line["bbox"],
            "spans": line["spans"],
            # 大字号行（通常是标题）按跨栏处理，避免被归入某一栏中间。
            "spanning": any(span["size"] >= body * 1.5 for span in line["spans"]),
        }
        for block in blocks
        for line in block["lines"]
    ]
    elements = line_elements + table_elements + page_image_elements(page)
    for element in order_blocks(elements):
        if element.get("table_markdown") is not None:
            parts.append(element["table_markdown"])
            continue
        if element.get("image"):
            parts.append(f"![PDF 图像]({element['image']['src']})")
            continue
        text = "".join(span["text"] for span in element.get("spans", []))
        if not text.strip():
            continue
        span_size = max((span["size"] for span in element["spans"]), default=body)
        level = _heading_level(span_size, body)
        formatted = _format_line(text)
        if formatted:
            parts.append(f"{'#' * level} {formatted}" if level else formatted)
    return "\n\n".join(_merge_list_items(parts))


def _merge_list_items(parts: list[str]) -> list[str]:
    """相邻的列表项合成紧凑列表，避免被空行拆成松散列表。"""
    merged: list[str] = []
    for part in parts:
        if merged and part.startswith("- ") and merged[-1].startswith("- "):
            merged[-1] = f"{merged[-1]}\n{part}"
        else:
            merged.append(part)
    return merged


class PdfToMarkdownConverter:
    def __init__(self, scanned_fallback: ScannedPdfFallback | None = None) -> None:
        self._scanned_fallback = scanned_fallback

    @guard_pdf
    def convert(self, context: ConversionContext) -> None:
        pymupdf = _pymupdf()
        document = pymupdf.open(context.source_path)
        try:
            from .pdf import _ensure_decryptable

            _ensure_decryptable(document)
            if document.page_count == 0:
                raise ConversionError("PDF 中没有可导出的页面")
            body = _body_font_size(document)
            pages: list[str] = []
            total = document.page_count
            for index, page in enumerate(document):
                context.abort_if_requested()
                pages.append(_page_to_markdown(page, body))
                context.progress((index + 1) * 100 / total if total else 100)
        finally:
            document.close()
        if not has_usable_text_layer(context.source_path):
            if self._scanned_fallback is not None:
                self._scanned_fallback.convert(context)
                return
            raise ConversionError(
                "该 PDF 没有文本层（疑似扫描件，或整页图片只剩零星几个字）；请先进行 OCR 或改用图片导出"
            )
        context.target_path.write_text("\n\n---\n\n".join(pages), encoding="utf-8")
