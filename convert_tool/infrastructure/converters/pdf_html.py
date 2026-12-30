"""PDF → HTML 双模式。

- **语义模式（默认）**：复用 `pdf_markdown` 的页级结构化（标题层级、列表、表格、阅读顺序），
  再转成语义 HTML5。产物可选中、可复制、可检索，表格是真 `<table>`，适合二次编辑与入库。
- **保真模式**：逐 span 按 PDF 坐标绝对定位，带字体/字号/颜色，页尺寸走 `@page`。
  外观接近 pdf2htmlEX，代价是文字虽然能选中，但结构退化成一堆定位盒子。

模式由 `CONVERT_PDF_HTML_MODE=semantic|fixed` 控制（默认 semantic）：两个模式共用同一个
`pdf → html` 目标，避免为了"保真"再造一个格式名，让用户在界面上无从选择。
"""

from __future__ import annotations

import logging
from html import escape
from pathlib import Path
from typing import Any

from convert_tool.domain.exceptions import ConversionError

from .contracts import ConversionContext, ScannedPdfFallback
from .input_guard import guard_pdf
from .pdf_font_map import map_font
from .pdf_images import page_image_elements
from .text_layer import has_usable_text_layer

logger = logging.getLogger(__name__)

_FIXED_CSS = """
html,body{margin:0;padding:0;background:#f3f4f6}
.page{position:relative;margin:12px auto;background:#fff;box-shadow:0 1px 4px rgba(0,0,0,.18);
overflow:hidden}
.page span{position:absolute;white-space:pre;transform-origin:0 0}
.page img{position:absolute}
"""


def _pymupdf():
    import pymupdf

    return pymupdf


def _html_document(title: str, sections: list[str], css: str | None = None) -> str:
    style = css if css is not None else _SEMANTIC_CSS
    return (
        '<!doctype html>\n<html lang="zh-CN"><head><meta charset="utf-8">\n'
        f"<title>{escape(title)}</title>\n<style>{style}</style></head>\n<body>\n"
        + "\n".join(sections)
        + "\n</body></html>\n"
    )


def _semantic_html(path: Path, context: ConversionContext) -> str:
    """按几何把同栏、同字号的相邻行并成段落，标题/列表/表格各归其位。

    为什么不直接 `pdf → markdown → html`：markdown 的每个行都是独立段落，
    两栏正文会被拆成一堆单行 `<p>`，既不可读也不可复制。这里保留 bbox，
    用「同一栏 + 同字号 + 行距小于 0.9 倍字号」判定续行，版面语义更接近原文。
    """
    pymupdf = _pymupdf()
    from .pdf_markdown import _body_font_size

    document = pymupdf.open(path)
    try:
        from .pdf import _ensure_decryptable

        _ensure_decryptable(document)
        if document.page_count == 0:
            raise ConversionError("PDF 中没有可导出的页面")
        body = _body_font_size(document)
        sections: list[str] = []
        total = document.page_count
        for index, page in enumerate(document):
            context.abort_if_requested()
            sections.append(
                f'<section class="page" data-page="{index + 1}">\n'
                + _page_semantic_html(page, body)
                + "\n</section>"
            )
            context.progress((index + 1) * 100 / total if total else 100)
    finally:
        document.close()

    plain = "".join(sections)
    if "<p" not in plain and "<h" not in plain and "<table" not in plain:
        raise ConversionError(
            "该 PDF 没有文本层（疑似扫描件）；请先做 OCR，或改用「PDF → 图片」导出"
        )
    return _html_document(path.stem, sections)


_SEMANTIC_CSS = """
body{font-family:"Microsoft YaHei",system-ui,sans-serif;max-width:940px;margin:0 auto;
padding:28px 20px 60px;line-height:1.8;color:#1f2328;background:#fff}
section.page{padding:0 0 18px;margin:0 0 18px;border-bottom:1px dashed #e5e7eb}
h1,h2,h3,h4{line-height:1.35;margin:1.1em 0 .5em}
p{margin:.55em 0;text-align:justify;text-indent:2em}
table{border-collapse:collapse;margin:1em 0;max-width:100%}
th,td{border:1px solid #d0d7de;padding:5px 9px;font-size:.92em;vertical-align:top}
th{background:#f6f8fa;font-weight:600}
ul,ol{margin:.6em 0 .6em 1.6em;padding:0}
li{margin:.25em 0}
a{color:#0969da}
.meta{color:#6b7280;font-size:12px}
figure.pdf-image{margin:1em 0;text-align:center}
figure.pdf-image img{max-width:100%;height:auto}
"""


def _join_line(previous: str, current: str) -> str:
    """中文续行不加空格，拉丁词之间补一个空格（避免 `word next` 粘成 `wordnext`）。"""
    if not previous:
        return current
    if (
        previous[-1].isascii()
        and previous[-1].isalnum()
        and current[0].isascii()
        and current[0].isalnum()
    ):
        return f"{previous} {current}"
    return previous + current


_BULLET_PREFIXES = ("•", "·", "●", "▪", "◦", "-", "–", "—", "*")


def _group_rows(elements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把同一基线上的碎片拼成一「行」。

    公式、上下标、被拆开的英文单词常常是同一 y 上的多个 span/line ——
    不合并就会变成一串单字符 `<p>`，既不可读也没法复制。
    """
    rows: list[dict[str, Any]] = []
    for element in elements:
        if element.get("table") or element.get("image"):
            rows.append(element)
            continue
        if not rows or rows[-1].get("table") or rows[-1].get("image"):
            rows.append(_as_row(element))
            continue
        current = rows[-1]
        x0, y0, x1, y1 = element["bbox"]
        cx0, cy0, cx1, cy1 = current["bbox"]
        overlap = min(y1, cy1) - max(y0, cy0)
        height = min(y1 - y0, cy1 - cy0) or 1.0
        gap = x0 - cx1
        if overlap / height >= 0.45 and gap <= max(12.0, current["size"] * 2.0):
            current["parts"].append((x0, "".join(span["text"] for span in element["spans"])))
            current["bbox"] = (min(cx0, x0), min(cy0, y0), max(cx1, x1), max(cy1, y1))
            current["size"] = max(
                current["size"],
                max((span["size"] for span in element["spans"]), default=current["size"]),
            )
        else:
            rows.append(_as_row(element))
    for row in rows:
        if row.get("table") or row.get("image"):
            continue
        row["text"] = "".join(text for _, text in sorted(row["parts"], key=lambda pair: pair[0]))
    return rows


def _as_row(element: dict[str, Any]) -> dict[str, Any]:
    return {
        "bbox": tuple(element["bbox"]),
        "size": max((float(span["size"]) for span in element["spans"]), default=10.0),
        "spanning": bool(element.get("spanning")),
        "parts": [(element["bbox"][0], "".join(span["text"] for span in element["spans"]))],
    }


def page_semantic_blocks(page: Any, body: float) -> list[dict[str, Any]]:
    """把一页正文归并成块序列（heading / paragraph / list / table）。

    HTML 与 XML 导出共用这一个模型：两种输出只是渲染方式不同，结构判定必须一致，
    否则「同一份 PDF 导 HTML 与导 XML 段落划分不同」会成为后续维护陷阱。
    """
    from .pdf_markdown import _heading_level
    from .reading_order import order_blocks

    tables = page.find_tables()
    table_rects = [table.bbox for table in tables.tables]
    table_elements: list[dict[str, Any]] = []
    for table in tables.tables:
        rows = [
            [("" if cell is None else str(cell)).strip() for cell in row]
            for row in (table.extract() or [])
        ]
        rows = [row for row in rows if any(row)]
        if len(rows) >= 2:
            table_elements.append(
                {"bbox": table.bbox, "spans": [], "spanning": True, "table_rows": rows}
            )

    blocks = [
        block
        for block in page.get_text("dict")["blocks"]
        if block.get("type") == 0 and not any(_overlap(block["bbox"], rect) for rect in table_rects)
    ]
    lines = [
        {
            "bbox": line["bbox"],
            "spans": line["spans"],
            "spanning": any(span["size"] >= body * 1.5 for span in line["spans"]),
        }
        for block in blocks
        for line in block["lines"]
    ]

    result: list[dict[str, Any]] = []
    paragraph = ""
    paragraph_size = 0.0
    paragraph_box: tuple[float, float, float, float] | None = None
    list_items: list[str] = []
    list_box: tuple[float, float, float, float] | None = None
    list_last_box: tuple[float, float, float, float] | None = None
    list_size = 0.0

    def union_box(
        left: tuple[float, float, float, float] | None,
        right: tuple[float, float, float, float],
    ) -> tuple[float, float, float, float]:
        if left is None:
            return right
        return (
            min(left[0], right[0]),
            min(left[1], right[1]),
            max(left[2], right[2]),
            max(left[3], right[3]),
        )

    def flush_paragraph() -> None:
        nonlocal paragraph, paragraph_box
        if paragraph.strip():
            result.append(
                {
                    "kind": "paragraph",
                    "text": paragraph.strip(),
                    "bbox": paragraph_box,
                    "size": paragraph_size,
                }
            )
        paragraph = ""
        paragraph_box = None

    def flush_list() -> None:
        nonlocal list_items, list_box, list_last_box
        if list_items:
            result.append(
                {
                    "kind": "list",
                    "items": list(list_items),
                    "bbox": list_box,
                    "size": list_size,
                }
            )
        list_items = []
        list_box = None
        list_last_box = None

    image_elements = page_image_elements(page)
    for row in _group_rows(order_blocks(lines + table_elements + image_elements)):
        if row.get("table_rows"):
            flush_paragraph()
            flush_list()
            result.append({"kind": "table", "rows": row["table_rows"], "bbox": row["bbox"]})
            continue
        if row.get("image"):
            flush_paragraph()
            flush_list()
            result.append(
                {
                    "kind": "image",
                    "src": row["image"]["src"],
                    "bbox": row["bbox"],
                    "width": row["image"].get("width", 0),
                    "height": row["image"].get("height", 0),
                }
            )
            continue
        text = row["text"]
        if not text.strip():
            continue
        if row["bbox"][1] > page.rect.height * 0.92 and text.strip().isdigit():
            continue  # 页脚页码，不进正文
        size = row["size"]
        x0, y0, x1, y1 = row["bbox"]
        level = _heading_level(size, body)
        stripped = text.strip()

        if level:
            flush_paragraph()
            flush_list()
            result.append(
                {
                    "kind": "heading",
                    "level": min(level, 4),
                    "text": stripped,
                    "bbox": (x0, y0, x1, y1),
                    "size": size,
                }
            )
            paragraph_size = size
            continue

        item = next(
            (
                prefix
                for prefix in _BULLET_PREFIXES
                if stripped.startswith((prefix + " ", prefix + "\u3000"))
            ),
            None,
        )
        if item:
            flush_paragraph()
            list_items.append(stripped[len(item) :].strip())
            box = (x0, y0, x1, y1)
            list_box = union_box(list_box, box)
            list_last_box = box
            list_size = size
            continue

        if list_items and row.get("spanning") is False and list_last_box is not None:
            # 列表之后紧接的缩进续行仍算同一项
            if abs(x0 - list_last_box[0]) < 8 and (y0 - list_last_box[3]) < 0.9 * size:
                list_items[-1] = _join_line(list_items[-1], stripped)
                box = (x0, y0, x1, y1)
                list_box = union_box(list_box, box)
                list_last_box = box
                continue
        if list_items:
            flush_list()

        indented = paragraph_box is not None and (x0 - paragraph_box[0]) > max(6.0, size * 1.2)
        continues = (
            paragraph_box is not None
            and not indented
            and abs(size - paragraph_size) <= max(0.8, paragraph_size * 0.12)
            and 0 <= (y0 - paragraph_box[3]) < 0.65 * size
            and _column_overlap(paragraph_box, (x0, y0, x1, y1)) > 0.5
        )
        if continues and paragraph_box is not None:
            paragraph = _join_line(paragraph, stripped)
            paragraph_box = (
                min(paragraph_box[0], x0),
                y0,
                max(paragraph_box[2], x1),
                y1,
            )
        else:
            flush_paragraph()
            paragraph = stripped
            paragraph_size = size
            paragraph_box = (x0, y0, x1, y1)

    flush_paragraph()
    flush_list()
    return result


def _page_semantic_html(page: Any, body: float) -> str:
    out: list[str] = []
    for block in page_semantic_blocks(page, body):
        if block["kind"] == "heading":
            out.append(f"<h{block['level']}>{escape(block['text'])}</h{block['level']}>")
        elif block["kind"] == "paragraph":
            out.append(f"<p>{escape(block['text'])}</p>")
        elif block["kind"] == "list":
            out.append(
                "<ul>" + "".join(f"<li>{escape(item)}</li>" for item in block["items"]) + "</ul>"
            )
        elif block["kind"] == "table":
            html = _table_from_rows(block["rows"])
            if html:
                out.append(html)
        elif block["kind"] == "image":
            out.append(
                f'<figure class="pdf-image"><img src="{escape(block["src"], quote=True)}" '
                'alt="PDF 图像"></figure>'
            )
    return "\n".join(out)


def _overlap(first: Any, second: Any) -> bool:
    return not (
        first[2] <= second[0]
        or second[2] <= first[0]
        or first[3] <= second[1]
        or second[3] <= first[1]
    )


def _column_overlap(first: Any, second: Any) -> float:
    width = min(first[2], second[2]) - max(first[0], second[0])
    if width <= 0:
        return 0.0
    narrower = min(first[2] - first[0], second[2] - second[0]) or 1.0
    return width / narrower


def _table_from_rows(rows: list[list[str]]) -> str:
    cleaned = [row for row in rows if any(cell for cell in row)]
    if len(cleaned) < 2:
        return ""
    width = max(len(row) for row in cleaned)
    body_rows = [
        "<tr>"
        + "".join(f"<td>{escape(cell)}</td>" for cell in row + [""] * (width - len(row)))
        + "</tr>"
        for row in cleaned
    ]
    return (
        "<table>\n<thead><tr>"
        + "".join(
            f"<th>{escape(cell)}</th>" for cell in cleaned[0] + [""] * (width - len(cleaned[0]))
        )
        + "</tr></thead>\n<tbody>\n"
        + "\n".join(body_rows[1:])
        + "\n</tbody>\n</table>"
    )


def _table_html(rows: list[list[Any]]) -> str:
    cleaned = [[("" if cell is None else str(cell)).strip() for cell in row] for row in rows]
    cleaned = [row for row in cleaned if any(cell for cell in row)]
    if len(cleaned) < 2:
        return ""
    width = max(len(row) for row in cleaned)
    body_rows = [
        "<tr>"
        + "".join(f"<td>{escape(cell)}</td>" for cell in row + [""] * (width - len(row)))
        + "</tr>"
        for row in cleaned
    ]
    return (
        "<table>\n<thead><tr>"
        + "".join(
            f"<th>{escape(cell)}</th>" for cell in cleaned[0] + [""] * (width - len(cleaned[0]))
        )
        + "</tr></thead>\n<tbody>\n"
        + "\n".join(body_rows[1:])
        + "\n</tbody>\n</table>"
    )


def _color_hex(value: Any) -> str:
    if not isinstance(value, int):
        return "#000000"
    return f"#{value & 0xFFFFFF:06x}"


def _fixed_html(path: Path, context: ConversionContext) -> str:
    pymupdf = _pymupdf()
    document = pymupdf.open(path)
    try:
        from .pdf import _ensure_decryptable

        _ensure_decryptable(document)
        if document.page_count == 0:
            raise ConversionError("PDF 中没有可导出的页面")
        pages: list[str] = []
        first_size: tuple[float, float] = (595.0, 842.0)
        total = document.page_count
        for index, page in enumerate(document):
            context.abort_if_requested()
            width, height = page.rect.width, page.rect.height
            if index == 0:
                first_size = (width, height)
            parts: list[str] = [
                f'<div class="page" style="width:{width:.2f}pt;height:{height:.2f}pt">'
            ]
            for element in page_image_elements(page):
                x0, y0, x1, y1 = element["bbox"]
                parts.append(
                    f'<img class="pdf-image-fixed" src="{escape(element["image"]["src"], quote=True)}" '
                    f'alt="" style="left:{x0:.2f}pt;top:{y0:.2f}pt;'
                    f'width:{max(1.0, x1 - x0):.2f}pt;height:{max(1.0, y1 - y0):.2f}pt">'
                )
            for block in page.get_text("dict").get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    direction = line.get("dir", (1, 0))
                    rotated = abs(direction[1]) > 0.02
                    for span in line.get("spans", []):
                        text = span.get("text", "")
                        if not text.strip():
                            continue
                        x0, y0, x1, y1 = span["bbox"]
                        size = float(span.get("size", 10.0)) or 10.0
                        color = _color_hex(span.get("color", 0))
                        family = map_font(span.get("font"))
                        style = [
                            f"left:{x0:.2f}pt",
                            f"top:{y0:.2f}pt",
                            f"font-size:{size:.2f}pt",
                            f"font-family:'{escape(family)}',sans-serif",
                            f"color:{color}",
                        ]
                        if rotated:
                            import math

                            angle = math.degrees(math.atan2(direction[1], direction[0]))
                            style.append(f"transform:rotate({angle:.2f}deg)")
                        if span.get("flags", 0) & 16:  # 16 = bold
                            style.append("font-weight:700")
                        if span.get("flags", 0) & 2:  # 2 = italic
                            style.append("font-style:italic")
                        parts.append(f'<span style="{";".join(style)}">{escape(text)}</span>')
            parts.append("</div>")
            pages.append("\n".join(parts))
            context.progress((index + 1) * 100 / total if total else 100)
    finally:
        document.close()

    if not pages:
        raise ConversionError("PDF 中没有可导出的页面")
    page_width, page_height = first_size
    size_rule = f"@page{{size:{page_width:.2f}pt {page_height:.2f}pt;margin:0}}"
    return (
        '<!doctype html>\n<html lang="zh-CN"><head><meta charset="utf-8">\n'
        f"<style>{size_rule}{_FIXED_CSS}</style></head>\n<body>\n"
        + "\n".join(pages)
        + "\n</body></html>\n"
    )


class PdfToHtmlConverter:
    """PDF → HTML。`mode` 为 semantic / fixed；semantic 下 `engine=model`（默认）时改由
    语义文档模型经 `document_ir.render.html` 渲染，`engine=classic` 为旧语义链路
    （fixed 绝对定位模式不受 engine 影响）。

    语义模式与 PDF → Markdown 同口径判定文本层：命中扫描件/稀薄文本层/乱码文本层
    时交给 `scanned_fallback`（OCR → 语义 HTML），未提供则报「没有文本层」，
    不再把几个水印字或乱码当正文渲染成「看似成功」的产物。
    """

    def __init__(
        self,
        mode: str = "semantic",
        engine: str = "model",
        scanned_fallback: ScannedPdfFallback | None = None,
    ) -> None:
        self._mode = "fixed" if str(mode).strip().lower() == "fixed" else "semantic"
        self._engine = "classic" if str(engine).strip().lower() == "classic" else "model"
        self._scanned_fallback = scanned_fallback

    @guard_pdf
    def convert(self, context: ConversionContext) -> None:
        context.abort_if_requested()
        if self._mode == "fixed":
            html = _fixed_html(context.source_path, context)
        else:
            if not _semantic_text_usable(context.source_path):
                if self._scanned_fallback is not None:
                    self._scanned_fallback.convert(context)
                    return
                raise ConversionError(
                    "该 PDF 没有文本层（疑似扫描件）；请先做 OCR，或改用「PDF → 图片」导出"
                )
            renderer = _model_html if self._engine == "model" else _semantic_html
            html = renderer(context.source_path, context)
        context.abort_if_requested()
        context.target_path.write_text(html, encoding="utf-8")


def _semantic_text_usable(path: Path) -> bool:
    """加密/零页错误优先抛出；其余按 `has_usable_text_layer` 判定文本层是否可用。"""
    from .pdf import _ensure_decryptable

    pymupdf = _pymupdf()
    document = pymupdf.open(path)
    try:
        _ensure_decryptable(document)
        if document.page_count == 0:
            raise ConversionError("PDF 中没有可导出的页面")
    finally:
        document.close()
    return has_usable_text_layer(path)


def _model_html(path: Path, context: ConversionContext) -> str:
    """语义文档模型渲染（P1-08）：标题/列表/表格/图片/图注来自同一份 `DocumentModel`。"""
    from convert_tool.infrastructure.document_ir.assemble import assemble_document_model
    from convert_tool.infrastructure.document_ir.render import render_html

    from .pdf import _ensure_decryptable
    from .text_layer import has_usable_text_layer

    pymupdf = _pymupdf()
    document = pymupdf.open(path)
    try:
        _ensure_decryptable(document)
        if document.page_count == 0:
            raise ConversionError("PDF 中没有可导出的页面")
    finally:
        document.close()
    if not has_usable_text_layer(path):
        raise ConversionError(
            "该 PDF 没有文本层（疑似扫描件）；请先做 OCR，或改用「PDF → 图片」导出"
        )
    context.abort_if_requested()
    model = assemble_document_model(path)
    context.abort_if_requested()
    context.progress(100)
    return render_html(model, title=path.stem)
