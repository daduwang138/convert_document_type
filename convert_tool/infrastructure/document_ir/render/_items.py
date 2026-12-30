"""渲染项：把 `DocumentModel` 每页的区域/块转成与目标格式无关的渲染项序列。

Markdown 与 HTML 两个渲染器共用这一层，保证同一份文档模型渲染出的两种产物在
块顺序、标题层级、列表分组、表格与图片归属上完全一致；目标格式的差异只在
`markdown.py` / `html.py` 的写法上。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

from ..model import (
    Cell,
    Figure,
    Formula,
    ListBlock,
    Page,
    Paragraph,
    ParagraphRole,
    RegionType,
    Table,
)

# 页眉/页脚/印章不进入可重排正文：页眉页脚是版式重复元素，印章是矢量/位图叠印。
_SKIP_REGION_TYPES = frozenset({RegionType.HEADER, RegionType.FOOTER, RegionType.SEAL})

# 列表项行首的项目符号（渲染时改写为目标格式的标准列表标记）。
_BULLET_MARKER_RE = re.compile(r"^\s*[•·▪▫◦●○■□◆◇‣⁃–—\-*+]\s*")
# 列表项行首的编号（有序列表：1. / 1、 / 1) / (1) / （1） / a. / ① 等）。
_ORDERED_MARKER_RE = re.compile(
    r"^\s*(?:"
    r"\d{1,3}\s*[.．、)）]"
    r"|[(（]\s*\d{1,3}\s*[)）]"
    r"|[a-zA-Z]\s*[.)）]"
    r"|[(（]\s*[a-zA-Z]\s*[)）]"
    r"|[ivxlcdmIVXLCDM]{1,6}\s*[.)]"
    r"|[①-⑳]"
    r")\s*"
)


@dataclass(frozen=True)
class HeadingItem:
    level: int
    text: str


@dataclass(frozen=True)
class ParagraphItem:
    text: str
    #: body（正文）/ caption（未归属到图表对象的图注）/ formula（公式）/ undetermined
    kind: str = "body"


@dataclass(frozen=True)
class ListItem:
    level: int
    text: str


@dataclass(frozen=True)
class ListGroup:
    ordered: bool
    items: tuple[ListItem, ...]


@dataclass(frozen=True)
class TableItem:
    table: Table
    caption: str = ""
    caption_above: bool = True


@dataclass(frozen=True)
class FigureItem:
    image_ref: str | None
    caption: str = ""
    caption_above: bool = False


@dataclass(frozen=True)
class TableGrid:
    """规范化后的表格网格：被合并跨度覆盖的位置记在 `covered`，空列已裁掉。"""

    rows: int
    cols: int
    header_rows: int
    cells: dict[tuple[int, int], Cell]
    covered: frozenset[tuple[int, int]]


def table_grid(table: Table) -> TableGrid | None:
    """把 `Table.cells` 规整成无重叠的网格，供 Markdown / HTML 两个渲染器共用。

    - 落在别的单元格跨度里的 `Cell` 视为重复碎片，直接忽略（并集只保留主单元格）；
    - 没有任何非空文本覆盖的列（重建三线表时常见的空首列）整列裁掉，跨度同步收窄；
    - 没有任何单元格时返回 None。
    """
    rows = max(int(table.rows), 1 + max((cell.row for cell in table.cells), default=-1))
    cols = max(int(table.cols), 1 + max((cell.col for cell in table.cells), default=-1))
    if rows <= 0 or cols <= 0:
        return None
    grid: dict[tuple[int, int], Cell] = {}
    covered: set[tuple[int, int]] = set()
    occupied: set[tuple[int, int]] = set()
    for cell in sorted(table.cells, key=lambda item: (int(item.row), int(item.col))):
        row, col = int(cell.row), int(cell.col)
        if not (0 <= row < rows and 0 <= col < cols) or (row, col) in occupied:
            continue
        row_span = min(max(int(cell.row_span), 1), rows - row)
        col_span = min(max(int(cell.col_span), 1), cols - col)
        # PyMuPDF 跨度识别在少数表上会产出相互重叠的矩形（如某行的跨列格横穿前面
        # 单元格的跨行区）。Word 的合并必须是非重叠矩形，这里按锚点收缩跨度到
        # 最大无冲突矩形，保证 Markdown/HTML/Word 三路网格一致且可渲染。
        while (row_span > 1 or col_span > 1) and any(
            (row + dr, col + dc) in occupied
            for dr in range(row_span)
            for dc in range(col_span)
        ):
            if col_span > 1:
                col_span -= 1
            else:
                row_span -= 1
        grid[(row, col)] = replace(cell, row=row, col=col, row_span=row_span, col_span=col_span)
        for dr in range(row_span):
            for dc in range(col_span):
                occupied.add((row + dr, col + dc))
                if dr or dc:
                    covered.add((row + dr, col + dc))
    if not grid:
        return None
    used_cols: set[int] = set()
    for cell in grid.values():
        if (cell.text or "").strip():
            used_cols.update(range(cell.col, cell.col + int(cell.col_span)))
    if not used_cols:
        return None
    col_map = {old: new for new, old in enumerate(sorted(used_cols))}
    if len(col_map) == cols:
        return TableGrid(
            rows, cols, min(max(int(table.header_rows), 0), rows), grid, frozenset(covered)
        )
    cells: dict[tuple[int, int], Cell] = {}
    new_covered: set[tuple[int, int]] = set()
    for (row, col), cell in grid.items():
        if col not in col_map:
            continue
        new_col = col_map[col]
        span = int(cell.col_span)
        kept = sum(1 for offset in range(span) if col + offset in col_map)
        if kept != span:
            cell = replace(cell, col=new_col, col_span=max(kept, 1))
        else:
            cell = replace(cell, col=new_col)
        cells[(row, new_col)] = cell
        for dr in range(int(cell.row_span)):
            for dc in range(int(cell.col_span)):
                if dr or dc:
                    new_covered.add((row + dr, new_col + dc))
    header_rows = min(max(int(table.header_rows), 0), rows)
    return TableGrid(rows, len(col_map), header_rows, cells, frozenset(new_covered))


@dataclass(frozen=True)
class PageItems:
    index: int
    items: tuple[object, ...]


def split_list_marker(text: str) -> tuple[str, str]:
    """拆出列表项行首标记，返回 (kind, 去掉标记后的正文)。kind 为 ordered / bullet。"""
    ordered = _ORDERED_MARKER_RE.match(text)
    if ordered:
        return "ordered", text[ordered.end() :].strip()
    bullet = _BULLET_MARKER_RE.match(text)
    if bullet:
        return "bullet", text[bullet.end() :].strip()
    return "bullet", text.strip()


def _single_line(text: str) -> str:
    return " ".join(line.strip() for line in text.splitlines() if line.strip())


def _cap(level: int) -> int:
    return min(max(int(level), 1), 6)


def page_items(page: Page) -> PageItems:
    """把一页的区域序列转成渲染项序列（保持 `Page.regions` 的阅读顺序）。"""
    items: list[object] = []
    pending: list[ListItem] = []
    pending_kind: str | None = None

    def flush_list() -> None:
        nonlocal pending, pending_kind
        if pending:
            items.append(ListGroup(ordered=pending_kind == "ordered", items=tuple(pending)))
        pending = []
        pending_kind = None

    def add_list_item(text: str, level: int) -> None:
        nonlocal pending_kind
        kind, body = split_list_marker(text)
        if not body:
            return
        if pending and pending_kind is not None and pending_kind != kind:
            flush_list()
        pending_kind = kind
        pending.append(ListItem(level=min(max(int(level), 0), 5), text=body))

    for region in page.regions:
        if region.type in _SKIP_REGION_TYPES:
            continue
        block = region.block
        if isinstance(block, Paragraph):
            text = block.text.strip()
            if not text:
                continue
            if block.role is ParagraphRole.LIST_ITEM or region.type is RegionType.LIST:
                add_list_item(text, block.list_level)
                continue
            flush_list()
            if block.role is ParagraphRole.HEADING or region.type is RegionType.TITLE:
                items.append(HeadingItem(level=_cap(block.level), text=_single_line(text)))
            elif block.role is ParagraphRole.CAPTION or region.type is RegionType.CAPTION:
                items.append(ParagraphItem(text=_single_line(text), kind="caption"))
            else:
                items.append(ParagraphItem(text=_single_line(text)))
            continue
        if isinstance(block, Table):
            flush_list()
            caption = block.caption.text.strip() if block.caption is not None else ""
            items.append(TableItem(table=block, caption=_single_line(caption)))
            continue
        if isinstance(block, Figure):
            flush_list()
            caption = block.caption.text.strip() if block.caption is not None else ""
            items.append(
                FigureItem(
                    image_ref=block.image_ref,
                    caption=_single_line(caption),
                    caption_above=bool(block.caption.above) if block.caption else False,
                )
            )
            continue
        if isinstance(block, Formula):
            flush_list()
            text = (block.latex or block.text or "").strip()
            if text:
                items.append(ParagraphItem(text=_single_line(text), kind="formula"))
            continue
        if isinstance(block, ListBlock):
            for paragraph in block.items:
                text = paragraph.text.strip()
                if text:
                    add_list_item(text, paragraph.list_level)
            continue

        # 没有块对象的区域：按区域类型兜底，尽量少丢字。
        if region.type is RegionType.FIGURE:
            # 矢量图形没有可引用的位图字节，Markdown/HTML 均无法内嵌；图注若独立成区会另行输出。
            continue
        text = _single_line(
            " ".join(line.text.strip() for line in region.lines if line.text.strip())
        )
        if not text:
            continue
        if region.type in (RegionType.LIST,):
            add_list_item(text, 0)
            continue
        flush_list()
        kind = "formula" if region.type is RegionType.FORMULA else "body"
        items.append(ParagraphItem(text=text, kind=kind))
    flush_list()
    return PageItems(index=page.index, items=tuple(items))
