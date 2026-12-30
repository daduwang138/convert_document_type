"""从语义文档模型渲染语义化 HTML5：h1–h6 标题、嵌套列表、真表格（含合并单元格）、
`<figure>/<figcaption>` 图片与图注，每页一个 `<section class="page" data-page="N">`。

只读 `DocumentModel`；页眉/页脚/印章等版式重复元素不进正文，与 Markdown 渲染器
共用 `render/_items.py` 的渲染项序列，两种产物结构一致。
"""

from __future__ import annotations

from html import escape

from ..model import DocumentModel, Table
from ._items import (
    FigureItem,
    HeadingItem,
    ListGroup,
    PageItems,
    ParagraphItem,
    TableItem,
    page_items,
    table_grid,
)

_CSS = """
body{font-family:"Microsoft YaHei",system-ui,sans-serif;max-width:940px;margin:0 auto;
padding:28px 20px 60px;line-height:1.8;color:#1f2328;background:#fff}
section.page{padding:0 0 18px;margin:0 0 18px;border-bottom:1px dashed #e5e7eb}
h1,h2,h3,h4,h5,h6{line-height:1.35;margin:1.1em 0 .5em}
p{margin:.55em 0;text-align:justify}
p.caption,caption,figcaption{color:#4b5563;font-size:.92em;text-align:center;margin:.4em 0}
p.formula{font-family:"Cambria Math","Times New Roman",serif;text-align:center}
table{border-collapse:collapse;margin:1em 0;max-width:100%}
th,td{border:1px solid #d0d7de;padding:5px 9px;font-size:.92em;vertical-align:top;text-align:left}
th{background:#f6f8fa;font-weight:600}
ul,ol{margin:.6em 0 .6em 1.6em;padding:0}
li{margin:.25em 0}
figure{margin:1em 0;text-align:center}
figure img{max-width:100%;height:auto}
"""


def _text(value: str) -> str:
    return " ".join((value or "").split())


def render_table(table: Table) -> str:
    grid = table_grid(table)
    if grid is None:
        return ""
    rows, cols = grid.rows, grid.cols
    header_rows = grid.header_rows

    def render_row(row: int) -> str:
        out: list[str] = []
        for col in range(cols):
            if (row, col) in grid.covered:
                continue
            cell = grid.cells.get((row, col))
            text = escape(_text(cell.text)) if cell is not None else ""
            is_header = row < header_rows or (cell is not None and bool(cell.is_header))
            tag = "th" if is_header else "td"
            attrs = ""
            if cell is not None and cell.row_span > 1:
                attrs += f' rowspan="{cell.row_span}"'
            if cell is not None and cell.col_span > 1:
                attrs += f' colspan="{cell.col_span}"'
            out.append(f"<{tag}{attrs}>{text}</{tag}>")
        return "".join(out)

    parts: list[str] = ["<table>"]
    if header_rows > 0:
        parts.append("<thead>")
        parts.extend(f"<tr>{render_row(row)}</tr>" for row in range(header_rows))
        parts.append("</thead>")
        body_rows = range(header_rows, rows)
    else:
        body_rows = range(rows)
    if len(body_rows) > 0:
        parts.append("<tbody>")
        parts.extend(f"<tr>{render_row(row)}</tr>" for row in body_rows)
        parts.append("</tbody>")
    parts.append("</table>")
    return "".join(parts)


def _render_list(group: ListGroup) -> str:
    tag = "ol" if group.ordered else "ul"
    items = list(group.items)

    def build(start: int, level: int) -> tuple[str, int]:
        parts: list[str] = []
        index = start
        while index < len(items):
            item = items[index]
            if item.level < level:
                break
            index += 1
            children = ""
            while index < len(items) and items[index].level > level:
                child_level = min(items[index].level, level + 1)
                sub, index = build(index, child_level)
                children += sub
            parts.append(f"<li>{escape(_text(item.text))}{children}</li>")
        return f"<{tag}>" + "".join(parts) + f"</{tag}>", index

    if not items:
        return ""
    rendered, _ = build(0, 0)
    return rendered


def _render_page(page: PageItems) -> str:
    out: list[str] = []
    for item in page.items:
        if isinstance(item, HeadingItem):
            text = escape(_text(item.text))
            if text:
                out.append(f"<h{item.level}>{text}</h{item.level}>")
        elif isinstance(item, ParagraphItem):
            text = escape(_text(item.text))
            if not text:
                continue
            if item.kind == "caption":
                out.append(f'<p class="caption">{text}</p>')
            elif item.kind == "formula":
                out.append(f'<p class="formula">{text}</p>')
            else:
                out.append(f"<p>{text}</p>")
        elif isinstance(item, ListGroup):
            rendered = _render_list(item)
            if rendered:
                out.append(rendered)
        elif isinstance(item, TableItem):
            table = render_table(item.table)
            caption = escape(_text(item.caption)) if item.caption else ""
            if table:
                if caption and item.caption_above:
                    table = table.replace("<table>", f"<table><caption>{caption}</caption>", 1)
                    out.append(table)
                elif caption:
                    out.append(table)
                    out.append(f'<p class="caption">{caption}</p>')
                else:
                    out.append(table)
            elif caption:
                out.append(f'<p class="caption">{caption}</p>')
        elif isinstance(item, FigureItem):
            caption = escape(_text(item.caption)) if item.caption else ""
            if caption and item.caption_above:
                out.append(f'<p class="caption">{caption}</p>')
            if item.image_ref:
                src = escape(item.image_ref, quote=True)
                alt = escape(_text(item.caption) or "PDF 图像", quote=True)
                if caption and not item.caption_above:
                    out.append(
                        f'<figure class="pdf-figure"><img src="{src}" alt="{alt}">'
                        f"<figcaption>{caption}</figcaption></figure>"
                    )
                else:
                    out.append(f'<figure class="pdf-figure"><img src="{src}" alt="{alt}"></figure>')
            elif caption and not item.caption_above:
                out.append(f'<p class="caption">{caption}</p>')
    return "\n".join(out)


def render_html(model: DocumentModel, *, title: str = "") -> str:
    sections: list[str] = []
    for ordinal, page in enumerate(model.pages):
        body = _render_page(page_items(page))
        sections.append(
            f'<section class="page" data-page="{ordinal + 1}">\n{body}\n</section>'
            if body
            else f'<section class="page" data-page="{ordinal + 1}"></section>'
        )
    page_title = escape(title or model.source_name or "文档")
    return (
        '<!doctype html>\n<html lang="zh-CN"><head><meta charset="utf-8">\n'
        f"<title>{page_title}</title>\n<style>{_CSS}</style></head>\n<body>\n"
        + "\n".join(sections)
        + "\n</body></html>\n"
    )
