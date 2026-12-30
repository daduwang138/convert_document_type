"""文档模型渲染器：`render_markdown` / `render_html` 只读 `DocumentModel`，与 PDF 访问解耦。"""

from ._items import TableGrid, table_grid
from .html import render_html
from .markdown import DEFAULT_PAGE_SEPARATOR, render_markdown, render_table

__all__ = [
    "DEFAULT_PAGE_SEPARATOR",
    "TableGrid",
    "render_html",
    "render_markdown",
    "render_table",
    "table_grid",
]
