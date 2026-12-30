"""从语义文档模型渲染 Markdown（GFM）：标题层级、紧凑/嵌套列表、管道表格、图片与图注。

只读 `DocumentModel`，不接触 PDF 字节；页面之间沿用现有 `PDF → Markdown` 的分页
分隔线 `\\n\\n---\\n\\n`，便于与旧产物逐页对照。
"""

from __future__ import annotations

import re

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

DEFAULT_PAGE_SEPARATOR = "\n\n---\n\n"

_BODY_ESCAPE_RE = re.compile(r"^(#{1,6}\s|[-*+]\s|>\s|\d{1,3}[.)]\s)")


def _escape_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("\n", " ").strip()


def _escape_paragraph(text: str) -> str:
    """正文行首若恰好长得像块级语法，就加反斜杠转义，避免被 Markdown 解析器误读。"""
    escaped = _escape_text(text)
    match = _BODY_ESCAPE_RE.match(escaped)
    if not match:
        return escaped
    for index, char in enumerate(escaped):
        if char in "#-*+>":
            return escaped[:index] + "\\" + escaped[index:]
        if char.isdigit():
            dot = escaped.find(".", index)
            close = escaped.find(")", index)
            pos = min(p for p in (dot, close) if p >= 0)
            return escaped[:pos] + "\\" + escaped[pos:]
    return escaped


def _escape_cell(value: str) -> str:
    text = " ".join((value or "").split())
    return text.replace("\\", "\\\\").replace("|", "\\|")


def table_matrix(table: Table) -> tuple[list[list[str]], int]:
    """把表格网格还原成二维文本矩阵与表头行数（无表头时按 GFM 规则取首行当表头）。"""
    grid = table_grid(table)
    if grid is None:
        return [], 0
    matrix = [["" for _ in range(grid.cols)] for _ in range(grid.rows)]
    for (row, col), cell in grid.cells.items():
        matrix[row][col] = cell.text or ""
    header_rows = grid.header_rows if grid.header_rows > 0 else 1
    return matrix, min(header_rows, grid.rows)


def render_table(table: Table) -> str:
    matrix, header_rows = table_matrix(table)
    if not matrix or not matrix[0]:
        return ""
    if not any(cell.strip() for row in matrix for cell in row):
        return ""
    cells = [[_escape_cell(cell) for cell in row] for row in matrix]
    header, *body = cells
    lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join("---" for _ in range(len(header))) + " |",
    ]
    lines.extend("| " + " | ".join(row) + " |" for row in body)
    return "\n".join(lines)


def _render_list(group: ListGroup) -> str:
    lines: list[str] = []
    counters: dict[int, int] = {}
    for item in group.items:
        level = item.level
        if group.ordered:
            for key in [key for key in counters if key > level]:
                del counters[key]
            counters[level] = counters.get(level, 0) + 1
            marker = f"{counters[level]}."
        else:
            marker = "-"
        lines.append(f"{'  ' * level}{marker} {item.text}")
    return "\n".join(lines)


def _render_page(page: PageItems) -> str:
    blocks: list[str] = []
    for item in page.items:
        if isinstance(item, HeadingItem):
            text = _escape_text(item.text)
            if text:
                blocks.append(f"{'#' * item.level} {text}")
        elif isinstance(item, ParagraphItem):
            text = _escape_paragraph(item.text)
            if text:
                blocks.append(text)
        elif isinstance(item, ListGroup):
            rendered = _render_list(item)
            if rendered:
                blocks.append(rendered)
        elif isinstance(item, TableItem):
            table = render_table(item.table)
            if item.caption:
                caption = _escape_paragraph(item.caption)
                if item.caption_above:
                    blocks.append(caption)
            if table:
                blocks.append(table)
            if item.caption and not item.caption_above:
                blocks.append(_escape_paragraph(item.caption))
        elif isinstance(item, FigureItem):
            if not item.image_ref:
                continue
            alt = _escape_cell(item.caption) if item.caption else "PDF 图像"
            image = f"![{alt}]({item.image_ref})"
            if item.caption and item.caption_above:
                blocks.append(_escape_paragraph(item.caption))
                blocks.append(image)
            else:
                blocks.append(image)
                if item.caption:
                    blocks.append(_escape_paragraph(item.caption))
    return "\n\n".join(blocks)


def render_markdown(model: DocumentModel, *, page_separator: str = DEFAULT_PAGE_SEPARATOR) -> str:
    # 空页也保留占位：页面序号与源 PDF 一一对应，逐页对照/评测才不会错位。
    pages = [_render_page(page_items(page)) for page in model.pages]
    return page_separator.join(pages)
