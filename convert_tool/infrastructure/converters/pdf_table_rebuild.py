"""PDF 无框表格的行列重建：按文本坐标还原 pdf2docx 退化的表格。

pdf2docx 与 PyMuPDF 的 `find_tables` 都依赖**框线**切分行列，遇到「只有外框、
内部没有竖线」的表格会退化：整块区域被当成一个单元格，行列结构丢失
（电子发票的明细表就是这种——表头 8 列，内部一条竖线都没有）。

这里不依赖框线切列，而是用**文本坐标**重建：

1. 用水平框线把表格区域切成若干「带」（带 = 一个逻辑子表）；
2. 带内按 **y 区间不重叠**切行——发票的表头行(y=151..160)与数据行(y=160..169)
   区间相接不重叠，用「中心距离」切会因容差过大把两行并成一行；
3. 带内第一行作为**列标签行**，定义各列的 x 槽位（相邻标签的 x 中点为界）；
4. 其余文本块按与列槽的 **x 重叠最大**归属到列；重叠不足时按中心距离就近归属。

数值常比列标签宽（发票单价 `100.318584070796` 左溢出到数量列），按重叠归属
能让它落回单价列——与原 PDF 的右对齐排版一致。
"""

from __future__ import annotations

from dataclasses import dataclass

# 列标签行的对齐判定：同行内文本块中心的 y 极差不超过行高的这个比例。
_HEADER_ALIGN_RATIO = 0.6
# 判定「这是列标签行」所需的最少列数。
_MIN_HEADER_COLUMNS = 2
# 文本块与列槽的 x 重叠小于列槽宽度的这个比例时，改用中心距离就近归属。
_MIN_OVERLAP_RATIO = 0.15
# 一个带内至少要有这么多个文本块才当作表格处理。
_MIN_BAND_ITEMS = 3
# 水平框线长度达到页面宽度的这个比例才算表格边界。
_MIN_RULE_WIDTH_RATIO = 0.6
# y 区间重叠超过这个比例即视为同一行。
_ROW_OVERLAP_RATIO = 0.5
# 单元格内容里出现制表符即视为多列内容（pdf2docx 用 \t 分隔同一行的多个单元格）。
TAB = "\t"
# 单元格内容里的换行数达到这个值即视为「多行块被塞进一格」的退化形态。
_DEGENERATE_LINES = 2


@dataclass(frozen=True)
class TextItem:
    """PDF 页面上的一个文本行片段。"""

    text: str
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def center_x(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def center_y(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def height(self) -> float:
        return max(self.y1 - self.y0, 1.0)


@dataclass(frozen=True)
class TableBand:
    """表格区域内的一个逻辑子表（由上下框线界定）。"""

    top: float
    bottom: float
    items: tuple[TextItem, ...]


def collect_text_items(page) -> list[TextItem]:
    """取页面上全部文本行片段（按 y 排序）。"""
    items: list[TextItem] = []
    for block in page.get_text("dict")["blocks"]:
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            text = "".join(span["text"] for span in line["spans"]).strip()
            if not text:
                continue
            x0, y0, x1, y1 = line["bbox"]
            items.append(TextItem(text=text, x0=x0, y0=y0, x1=x1, y1=y1))
    items.sort(key=lambda item: (item.center_y, item.x0))
    return items


def horizontal_rules(page) -> list[float]:
    """页面上够长的水平线（表格边界）的 y 坐标，升序。"""
    width = page.rect.width
    threshold = width * _MIN_RULE_WIDTH_RATIO
    ys: set[float] = set()
    for drawing in page.get_drawings():
        for item in drawing.get("items", []):
            if item[0] != "l":
                continue
            start, end = item[1], item[2]
            if abs(end.y - start.y) >= 0.5:
                continue
            if abs(end.x - start.x) < threshold:
                continue
            ys.add(round((start.y + end.y) / 2, 2))
    return sorted(ys)


def detect_bands(page) -> list[TableBand]:
    """按水平框线把表格区域切成有序的带；没有框线时返回空列表。"""
    rules = horizontal_rules(page)
    if len(rules) < 2:
        return []
    items = collect_text_items(page)
    bands: list[TableBand] = []
    for index in range(len(rules) - 1):
        top, bottom = rules[index], rules[index + 1]
        inside = tuple(item for item in items if top < item.center_y < bottom)
        if len(inside) >= _MIN_BAND_ITEMS:
            bands.append(TableBand(top=top, bottom=bottom, items=inside))
    return bands


def group_rows(items: list[TextItem]) -> list[list[TextItem]]:
    """按 y 区间是否重叠把文本块聚成行。

    用区间重叠而非中心距离：发票的表头行(y=151..160)与数据行(y=160..169)
    区间相接但不重叠，中心距离切分会把两行并成一行。
    """
    rows: list[list[TextItem]] = []
    for item in sorted(items, key=lambda entry: (entry.y0, entry.x0)):
        placed = False
        for row in rows:
            row_top = min(member.y0 for member in row)
            row_bottom = max(member.y1 for member in row)
            overlap = min(row_bottom, item.y1) - max(row_top, item.y0)
            span = min(row_bottom - row_top, item.y1 - item.y0)
            if span > 0 and overlap / span >= _ROW_OVERLAP_RATIO:
                row.append(item)
                placed = True
                break
        if not placed:
            rows.append([item])
    for row in rows:
        row.sort(key=lambda member: member.x0)
    rows.sort(key=lambda row: min(member.y0 for member in row))
    return rows


def looks_like_header(row: list[TextItem]) -> bool:
    """列标签行：块数够多，且 y 对齐整齐。"""
    if len(row) < _MIN_HEADER_COLUMNS:
        return False
    centers = [item.center_y for item in row]
    spread = max(centers) - min(centers)
    height = max((item.height for item in row), default=1.0)
    return spread <= height * _HEADER_ALIGN_RATIO


def column_bounds(header: list[TextItem]) -> list[tuple[float, float]]:
    """列槽的 x 区间：相邻列标签的中点为界。"""
    spans = sorted((item.x0, item.x1) for item in header)
    merged: list[list[float]] = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    bounds: list[tuple[float, float]] = []
    for index, (start, end) in enumerate(merged):
        if index + 1 < len(merged):
            bounds.append((start, (end + merged[index + 1][0]) / 2))
        else:
            bounds.append((start, end))
    return bounds


def assign_column(bounds: list[tuple[float, float]], item: TextItem) -> int:
    """把文本块归属到列：优先 x 重叠最大，其次中心距离最近。"""
    best_index = 0
    best_overlap = 0.0
    for index, (start, end) in enumerate(bounds):
        overlap = min(item.x1, end) - max(item.x0, start)
        if overlap > best_overlap:
            best_overlap = overlap
            best_index = index
    if best_overlap > 0:
        width = bounds[best_index][1] - bounds[best_index][0]
        if width > 0 and best_overlap >= width * _MIN_OVERLAP_RATIO:
            return best_index
    center = item.center_x
    return min(
        range(len(bounds)),
        key=lambda index: abs(center - (bounds[index][0] + bounds[index][1]) / 2),
    )


def rebuild_band(band: TableBand) -> list[list[str]]:
    """带 → 二维表格；识别不出规整行列时返回空列表。

    内第一行作为列标签行（表格的通用结构约定：表头紧贴上框线）。
    """
    rows = group_rows(list(band.items))
    if len(rows) < 2:
        return []
    header = rows[0]
    if not looks_like_header(header):
        return []
    bounds = column_bounds(header)
    if len(bounds) < _MIN_HEADER_COLUMNS:
        return []

    matrix: list[list[str]] = []
    for row in rows:
        line = ["" for _ in bounds]
        for item in row:
            index = assign_column(bounds, item)
            current = line[index]
            line[index] = f"{current} {item.text}" if current else item.text
        if any(line):
            matrix.append(line)
    return matrix


def is_degenerate_cell(text: str) -> bool:
    """判断单元格是否是「多行多列被塞进一格」的退化形态。

    pdf2docx 用 `\\t` 分隔同一行的多个单元格、用换行分隔不同行。退化单元格
    的文本里同时出现制表符和多行内容。
    """
    if TAB not in text:
        return False
    return text.count("\n") + 1 >= _DEGENERATE_LINES
