"""PDF 票据/表单按坐标重建 DOCX（对齐 WPS / 数科 Suwell 的绝对定位做法）。

pdf2docx 是「文本流重排」：先猜版面块，再按阅读顺序写段落，表格靠框线切分。
电子发票这类**表单型页面**因此必然走样——明细表内部没有竖线，整块内容会被塞进
一个横跨全行的单元格；合并单元格被展开成重复列；监制章被切成碎片。

WPS / Suwell 的「几乎无损」不是更强的重排算法，而是**放弃重排、按坐标重建**：

1. 用矢量框线把页面切成「带」（band = 一个逻辑子表）；
2. 带内用文本坐标切行、切列，得到单元格矩阵；
3. 单元格直接写成 Word 表格，列宽 / 行高 / 边框颜色与粗细全部取自 PDF 坐标；
4. 文字用「段前距 + 左缩进 + 制表位」放回单元格内的原位置，字体、字号、颜色照抄；
5. 图片与矢量图形（二维码、监制章、装饰线）按页面绝对坐标浮动锚定，不参与文本流。

因此本模块只在页面呈明显「票据/表单」特征时启用，其余文档仍走 pdf2docx。
"""

from __future__ import annotations

import io
import logging
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast
from xml.sax.saxutils import escape

from convert_tool.domain.exceptions import ConversionError
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

logger = logging.getLogger(__name__)

# 1 磅 = 20 twip；1 磅 = 12700 EMU
TWIPS_PER_PT = 20
EMU_PER_PT = 12700
_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"

# 票据关键词：命中才考虑走坐标重建，避免把普通论文/报告误判成表单。
_INVOICE_HINTS = (
    "发票",
    "票据",
    "增值税",
    "行程单",
    "火车票",
    "航空运输电子客票",
    "完税证明",
)
# 单次最多重建的页数；再多说明不是「一叠票据」而是长文档。
_MAX_FORM_PAGES = 12
# 长横线 / 长竖线的判定比例：构成表格外框的线必须够长。
_LONG_RULE_WIDTH_RATIO = 0.45
_LONG_RULE_HEIGHT_RATIO = 0.20
# 表格区域至少要占页面这个比例，否则不认为是表单。
_MIN_REGION_AREA_RATIO = 0.15
# 文字行聚类的 y 重叠比例。
_ROW_OVERLAP_RATIO = 0.4
# 同一行内两个文本块间距超过该值（磅）时用制表位对齐，否则直接拼接。
_TAB_GAP_PT = 8.0
# 图片渲染倍率：288 DPI，足够打印，体积可控。
_RENDER_ZOOM = 4.0
# 页边距（磅）：与参考件一致，正文左边界 12.4，上边界 20。
_MARGIN_LEFT = 12.4
_MARGIN_TOP = 20.0
# 页眉三栏宽度：标题 / 标签 / 数值。
_HEADER_COLUMNS = (420.9, 48.1, 112.9)


@dataclass(frozen=True)
class TextRun:
    """一个 PDF 文本片段（同一字体/字号/颜色）。"""

    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    size: float
    color: int
    font: str
    bold: bool
    vertical: bool

    @property
    def center_x(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def center_y(self) -> float:
        return (self.y0 + self.y1) / 2


@dataclass(frozen=True)
class Rule:
    """一条水平或垂直框线。"""

    horizontal: bool
    pos: float
    start: float
    end: float
    color: tuple[float, float, float]
    width: float

    @property
    def length(self) -> float:
        return self.end - self.start


@dataclass
class Cell:
    """表格里的一个单元格（已合并后的逻辑单元）。"""

    x0: float
    x1: float
    y0: float
    y1: float
    runs: list[TextRun] = field(default_factory=list)
    vertical: bool = False


@dataclass
class Row:
    y0: float
    y1: float
    cells: list[Cell] = field(default_factory=list)


@dataclass
class Rect:
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def area(self) -> float:
        return self.width * self.height


@dataclass
class PageLayout:
    rows: list[Row]
    region: Rect
    outside: list[TextRun]
    images: list[tuple[Rect, bool]]  # (位置, 是否置于文字下层)
    horizontal: list[Rule]
    vertical: list[Rule]


# ---------------------------------------------------------------------------
# PDF 结构提取
# ---------------------------------------------------------------------------


def _decode_font_name(raw: str) -> str:
    """还原 PyMuPDF 给出的字体名。

    PDF 里嵌入的中文字体名常被按 Latin-1 解码成乱码（`æ¥·ä½“` 实为「楷体」），
    先按 Latin-1 取回字节再按 UTF-8 解码即可还原。
    """
    try:
        return raw.encode("latin-1", "ignore").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):  # pragma: no cover - 防御
        return raw


def _word_font(raw: str) -> str:
    """把 PDF 字体名映射到 Word 里存在的中文字体。"""
    name = _decode_font_name(raw)
    key = name.lower().replace(" ", "")
    if "楷" in name or "kai" in key:
        return "KaiTi"
    if "仿宋" in name or "fangsong" in key:
        return "FangSong"
    if "黑" in name or "hei" in key:
        return "SimHei"
    if "宋" in name or "song" in key or "simsun" in key:
        return "SimSun"
    if "courier" in key:
        return "Courier New"
    if "arial" in key:
        return "Arial"
    return "SimSun"


def _collect_runs(page) -> list[TextRun]:
    """提取页面全部文本片段，并把竖排单字合并成一条竖排文本。"""
    runs: list[TextRun] = []
    for block in page.get_text("dict")["blocks"]:
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            direction = line.get("dir", (1, 0))
            vertical = abs(direction[1]) > abs(direction[0])
            for span in line.get("spans", []):
                text = span.get("text", "")
                if not text.strip():
                    continue
                x0, y0, x1, y1 = span["bbox"]
                runs.append(
                    TextRun(
                        text=text,
                        x0=min(x0, x1),
                        y0=min(y0, y1),
                        x1=max(x0, x1),
                        y1=max(y0, y1),
                        size=float(span.get("size", 10.0)),
                        color=int(span.get("color", 0)),
                        font=_word_font(str(span.get("font", ""))),
                        bold=bool(int(span.get("flags", 0)) & 16),
                        vertical=vertical,
                    )
                )
    return _merge_vertical_stacks(runs)


def _merge_vertical_stacks(runs: list[TextRun]) -> list[TextRun]:
    """合并 `dir` 已是竖排的文本行（少数 PDF 会逐字给出）。

    逐字横排、纵向堆叠的中文（购买方信息）不在这里处理——它们必须结合单元格
    边界才能可靠识别，见 `_merge_column_stacks`。
    """
    rotated = [run for run in runs if run.vertical]
    horizontal = [run for run in runs if not run.vertical]
    stacks: list[list[int]] = []
    for index, run in enumerate(rotated):
        for stack in stacks:
            last = rotated[stack[-1]]
            same_column = abs(last.x0 - run.x0) < 2.0 and abs(last.x1 - run.x1) < 2.0
            gap = run.y0 - last.y1
            if same_column and -1.0 <= gap <= max(last.size, run.size) * 1.2:
                stack.append(index)
                break
        else:
            stacks.append([index])

    stacked = {index for stack in stacks if len(stack) >= 2 for index in stack}
    result = [run for index, run in enumerate(rotated) if index not in stacked]
    for stack in stacks:
        if len(stack) < 2:
            continue
        items = sorted((rotated[index] for index in stack), key=lambda item: item.y0)
        first = items[0]
        result.append(
            TextRun(
                text="".join(item.text for item in items),
                x0=min(item.x0 for item in items),
                y0=first.y0,
                x1=max(item.x1 for item in items),
                y1=max(item.y1 for item in items),
                size=first.size,
                color=first.color,
                font=first.font,
                bold=first.bold,
                vertical=True,
            )
        )
    return result + horizontal


def _merge_column_stacks(
    runs: list[TextRun], bounds: Sequence[tuple[float, float]]
) -> list[TextRun]:
    """把「窄列里逐字堆叠的中文」合并成一条竖排文本。

    只在有竖线切出的结构化单元格里做：发票的「购买方信息 / 销售方信息 / 备注」
    是逐字横排、纵向堆叠的，`dir` 不会标记为竖排；而明细表里同列的两个「打」
    虽然也纵向相邻，但那是两行数据，不能合并——所以必须先有单元格边界。
    """
    result = list(runs)
    for start, end in bounds:
        column = [run for run in result if start <= run.center_x < end]
        if len(column) < 2:
            continue
        if not all(len(run.text.strip()) == 1 and not run.text.isascii() for run in column):
            continue
        if len({run.text for run in column}) != len(column):
            continue
        column.sort(key=lambda run: run.y0)
        consecutive = all(
            -1.0 <= second.y0 - first.y1 <= max(first.size, second.size) * 1.2
            for first, second in zip(column, column[1:], strict=False)
        )
        if not consecutive:
            continue
        first = column[0]
        merged = TextRun(
            text="".join(run.text for run in column),
            x0=min(run.x0 for run in column),
            y0=first.y0,
            x1=max(run.x1 for run in column),
            y1=max(run.y1 for run in column),
            size=first.size,
            color=first.color,
            font=first.font,
            bold=first.bold,
            vertical=True,
        )
        removed = {id(run) for run in column}
        result = [run for run in result if id(run) not in removed]
        result.append(merged)
    return result


def _rule_from_segment(p1, p2, color, width: float) -> Rule | None:
    dx = abs(p2.x - p1.x)
    dy = abs(p2.y - p1.y)
    if dy <= 1.0 and dx >= 6.0:
        return Rule(True, (p1.y + p2.y) / 2, min(p1.x, p2.x), max(p1.x, p2.x), color, width)
    if dx <= 1.0 and dy >= 6.0:
        return Rule(False, (p1.x + p2.x) / 2, min(p1.y, p2.y), max(p1.y, p2.y), color, width)
    return None


def _collect_rules(page) -> tuple[list[Rule], list[Rule]]:
    """提取全部水平/垂直框线，并把同一条线上的碎片合并。"""
    horizontal: list[Rule] = []
    vertical: list[Rule] = []
    for drawing in page.get_drawings():
        color = drawing.get("color") or (0.0, 0.0, 0.0)
        width = float(drawing.get("width") or 0.5)
        for item in drawing.get("items", []):
            kind = item[0]
            if kind == "l":
                rule = _rule_from_segment(item[1], item[2], color, width)
                if rule is not None:
                    (horizontal if rule.horizontal else vertical).append(rule)
            elif kind == "re":
                rect = item[1]
                for start, end in (
                    (rect.tl, rect.tr),
                    (rect.bl, rect.br),
                    (rect.tl, rect.bl),
                    (rect.tr, rect.br),
                ):
                    rule = _rule_from_segment(start, end, color, width)
                    if rule is not None:
                        (horizontal if rule.horizontal else vertical).append(rule)
    return _merge_rules(horizontal), _merge_rules(vertical)


def _merge_rules(rules: list[Rule]) -> list[Rule]:
    """把共线且相邻/重叠的线段合并成一条长线。"""
    if not rules:
        return []
    ordered = sorted(rules, key=lambda rule: (round(rule.pos, 1), rule.start))
    merged: list[Rule] = []
    for rule in ordered:
        target = None
        for existing in merged:
            if abs(existing.pos - rule.pos) > 1.2:
                continue
            if rule.start <= existing.end + 1.5 and rule.end >= existing.start - 1.5:
                target = existing
                break
        if target is None:
            merged.append(rule)
            continue
        start = min(target.start, rule.start)
        end = max(target.end, rule.end)
        color = target.color if target.length >= rule.length else rule.color
        width = max(target.width, rule.width)
        merged[merged.index(target)] = Rule(target.horizontal, target.pos, start, end, color, width)
    merged.sort(key=lambda rule: (rule.pos, rule.start))
    return merged


def _table_region(horizontal: list[Rule], vertical: list[Rule], page) -> Rect | None:
    """用够长的框线围出表格区域；不构成表单时返回 None。"""
    page_width = page.rect.width
    page_height = page.rect.height
    long_h = [rule for rule in horizontal if rule.length >= page_width * _LONG_RULE_WIDTH_RATIO]
    long_v = [rule for rule in vertical if rule.length >= page_height * _LONG_RULE_HEIGHT_RATIO]
    if len(long_h) < 3 or len(long_v) < 2:
        return None
    region = Rect(
        min(rule.pos for rule in long_v),
        min(rule.pos for rule in long_h),
        max(rule.pos for rule in long_v),
        max(rule.pos for rule in long_h),
    )
    if region.width < page_width * 0.5 or region.height < page_height * 0.15:
        return None
    if region.area < page_width * page_height * _MIN_REGION_AREA_RATIO:
        return None
    return region


def _covers(rule: Rule, lo: float, hi: float, ratio: float = 0.5) -> bool:
    """线段是否覆盖 [lo, hi] 这个区间（按比例）。"""
    overlap = min(hi, rule.end) - max(lo, rule.start)
    return overlap >= (hi - lo) * ratio


def _band_rules(horizontal: list[Rule], region: Rect) -> list[float]:
    """构成表格行边界的水平线 y 坐标。"""
    ys = {
        rule.pos
        for rule in horizontal
        if rule.start <= region.x0 + 4
        and rule.end >= region.x1 - 4
        and region.y0 - 1 <= rule.pos <= region.y1 + 1
    }
    ys.add(region.y0)
    ys.add(region.y1)
    return sorted(ys)


def _group_lines(runs: list[TextRun]) -> list[list[TextRun]]:
    """按 y 区间重叠把文本片段聚成行（同一行可能有多段不同字体）。"""
    rows: list[list[TextRun]] = []
    for run in sorted(runs, key=lambda item: (item.y0, item.x0)):
        for row in rows:
            top = min(item.y0 for item in row)
            bottom = max(item.y1 for item in row)
            overlap = min(bottom, run.y1) - max(top, run.y0)
            span = min(bottom - top, run.y1 - run.y0)
            if span > 0 and overlap / span >= _ROW_OVERLAP_RATIO:
                row.append(run)
                break
        else:
            rows.append([run])
    rows.sort(key=lambda row: min(item.y0 for item in row))
    return rows


def _column_bounds(
    header: list[TextRun],
    runs: list[TextRun],
    left: float,
    right: float,
) -> list[tuple[float, float]]:
    """用一行「列标签」的 x 区间定义列槽位；首尾延伸到表格边缘。

    列边界取相邻标签的中点，再用**数据行**修正：发票的单价 `100.318584070796`
    比表头宽，会向左溢出到数量列，此时把边界推到该文本的左边缘，保证数值
    落在同一格里（否则缩进会被截成 0，数字整体右移）。
    """
    spans = sorted((run.x0, run.x1) for run in header)
    merged: list[list[float]] = []
    for start, end in spans:
        if merged and start <= merged[-1][1] + 1.0:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    if len(merged) < 2:
        return [(left, right)]
    edges = [left]
    for index in range(len(merged) - 1):
        edges.append((merged[index][1] + merged[index + 1][0]) / 2)
    edges.append(right)

    for index in range(1, len(edges) - 1):
        edge = edges[index]
        for run in runs:
            if run.x0 >= edge - 0.5 or run.x1 <= edge + 0.5:
                continue
            if run.center_x > edge:
                edge = min(edge, run.x0)
            else:
                edge = max(edge, run.x1)
        edges[index] = max(edges[index - 1] + 2.0, min(edge, edges[index + 1] - 2.0))

    return [(edges[index], edges[index + 1]) for index in range(len(edges) - 1)]


def _assign_column(bounds: Sequence[tuple[float, float]], run: TextRun) -> int:
    """把文本片段归到 x 重叠最大的列；无重叠时取中心最近。"""
    best = 0
    best_overlap = 0.0
    for index, (start, end) in enumerate(bounds):
        overlap = min(run.x1, end) - max(run.x0, start)
        if overlap > best_overlap:
            best_overlap = overlap
            best = index
    if best_overlap > 0:
        return best
    return min(
        range(len(bounds)),
        key=lambda index: abs(run.center_x - (bounds[index][0] + bounds[index][1]) / 2),
    )


def _layout_band(
    runs: list[TextRun],
    vertical: list[Rule],
    region: Rect,
    top: float,
    bottom: float,
) -> list[Row]:
    """把一个「带」切成若干行 × 列的单元格。"""
    # 带内有竖线：按竖线切列（发票的购买方/销售方、价税合计、备注区）。
    internal = [
        rule.pos
        for rule in vertical
        if region.x0 + 2 < rule.pos < region.x1 - 2 and _covers(rule, top, bottom)
    ]
    if internal:
        edges = sorted({region.x0, *internal, region.x1})
        bounds = [(edges[index], edges[index + 1]) for index in range(len(edges) - 1)]
        # 结构化单元格里的竖排标签（购买方信息 / 备注）先合并成一条。
        runs = _merge_column_stacks(runs, bounds)

    rows = _group_lines(runs)
    if not rows:
        return []
    if not internal:
        # 无竖线的明细表：列由表头的文本槽位定义，数据行只用于修正溢出的列。
        bounds = _column_bounds(rows[0], [run for row in rows for run in row], region.x0, region.x1)

    result: list[Row] = []
    for index, line in enumerate(rows):
        row_top = top if index == 0 else (rows[index - 1][-1].y1 + line[0].y0) / 2
        row_bottom = bottom if index == len(rows) - 1 else (line[-1].y1 + rows[index + 1][0].y0) / 2
        cells = [Cell(start, end, row_top, row_bottom) for start, end in bounds]
        for run in line:
            cells[_assign_column(bounds, run)].runs.append(run)
        for cell in cells:
            cell.vertical = bool(cell.runs) and all(run.vertical for run in cell.runs)
        result.append(Row(row_top, row_bottom, cells))
    return result


def _inside(run: TextRun, region: Rect) -> bool:
    return (
        region.x0 - 1 <= run.center_x <= region.x1 + 1
        and region.y0 - 1 <= run.center_y <= region.y1 + 1
    )


def _build_layout(page) -> PageLayout | None:
    horizontal, vertical = _collect_rules(page)
    region = _table_region(horizontal, vertical, page)
    if region is None:
        return None
    runs = _collect_runs(page)
    inside = [run for run in runs if _inside(run, region)]
    if not inside:
        return None

    rows: list[Row] = []
    boundaries = _band_rules(horizontal, region)
    for index in range(len(boundaries) - 1):
        top, bottom = boundaries[index], boundaries[index + 1]
        if bottom - top < 2.0:
            continue
        band = [run for run in inside if top <= run.center_y < bottom]
        rows.extend(_layout_band(band, vertical, region, top, bottom))
    if not rows:
        return None

    outside = [run for run in runs if not _inside(run, region)]
    return PageLayout(
        rows=rows,
        region=region,
        outside=outside,
        images=_collect_images(page, region, runs),
        horizontal=horizontal,
        vertical=vertical,
    )


def _collect_images(page, region: Rect, runs: list[TextRun]) -> list[tuple[Rect, bool]]:
    """收集需要按坐标锚定的图片与矢量图形。

    返回 (矩形, 是否置于文字下层)：与文字重叠的图（监制章压在标题上）必须放到
    文字下层，否则会盖住标题；不重叠的图（二维码、装饰线）放上层即可。
    完全落在页面外或铺满整页的图形组直接丢弃。
    """
    page_width = page.rect.width
    page_height = page.rect.height
    page_area = page_width * page_height
    images: list[tuple[Rect, bool]] = []
    block_rects: list[Rect] = []

    def overlaps_text(rect: Rect) -> bool:
        for run in runs:
            width = min(rect.x1, run.x1) - max(rect.x0, run.x0)
            height = min(rect.y1, run.y1) - max(rect.y0, run.y0)
            if width <= 0 or height <= 0:
                continue
            if width * height >= (run.x1 - run.x0) * (run.y1 - run.y0) * 0.25:
                return True
        return False

    for block in page.get_text("dict")["blocks"]:
        if block.get("type") != 1:
            continue
        x0, y0, x1, y1 = block["bbox"]
        rect = Rect(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        if rect.width < 4 or rect.height < 4:
            continue
        if rect.x1 > page_width - 0.5 or rect.y1 > page_height - 0.5:
            continue
        block_rects.append(rect)
        images.append((rect, overlaps_text(rect)))

    try:
        drawings = list(page.get_drawings(extended=True))
    except TypeError:  # pragma: no cover - 旧版 PyMuPDF
        drawings = []
    for drawing in drawings:
        if drawing.get("type") != "group":
            continue
        rect = drawing.get("rect")
        if rect is None or rect.width < 4 or rect.height < 4:
            continue
        if rect.width * rect.height > page_area * 0.5:
            continue
        if rect.x1 > page_width - 0.5 or rect.y1 > page_height - 0.5:
            continue
        # 同一位置的位图已经收过（监制章既是图片又是图形组），不要重复渲染。
        if any(
            abs(rect.x0 - block.x0) < 2
            and abs(rect.y0 - block.y0) < 2
            and abs(rect.x1 - block.x1) < 2
            and abs(rect.y1 - block.y1) < 2
            for block in block_rects
        ):
            continue
        images.append((Rect(rect.x0, rect.y0, rect.x1, rect.y1), True))

    # 表格外的零散矢量（标题下的双横线、价税合计前的 ⊗）也要保留。
    extras: list[Rect] = []
    for drawing in page.get_drawings():
        items = drawing.get("items", [])
        rect = drawing.get("rect")
        if not items or rect is None:
            continue
        area = Rect(rect.x0, rect.y0, rect.x1, rect.y1)
        if area.x1 > page_width - 0.5 or area.y1 > page_height - 0.5:
            continue
        has_curve = any(item[0] == "c" for item in items)
        is_line = area.height <= 1.5 or area.width <= 1.5
        if is_line and area.y1 < region.y0 and max(area.width, area.height) >= 6:
            extras.append(area)
        elif has_curve and area.width < 40 and area.height < 40:
            extras.append(area)
    images.extend((rect, overlaps_text(rect)) for rect in _merge_nearby(extras))
    return images


def _merge_nearby(rects: list[Rect]) -> list[Rect]:
    """把紧邻的装饰线合成一张图，避免 Word 里出现大量碎片。"""
    merged: list[Rect] = []
    for rect in sorted(rects, key=lambda item: (item.y0, item.x0)):
        for index, existing in enumerate(merged):
            horizontal_gap = max(existing.x0, rect.x0) - min(existing.x1, rect.x1)
            vertical_gap = max(existing.y0, rect.y0) - min(existing.y1, rect.y1)
            if horizontal_gap <= 2 and vertical_gap <= 3:
                merged[index] = Rect(
                    min(existing.x0, rect.x0),
                    min(existing.y0, rect.y0),
                    max(existing.x1, rect.x1),
                    max(existing.y1, rect.y1),
                )
                break
        else:
            merged.append(rect)
    return merged


# ---------------------------------------------------------------------------
# DOCX 生成
# ---------------------------------------------------------------------------


def _hex_color(color: int) -> str:
    return f"{color & 0xFFFFFF:06X}"


def _rule_hex(rule: Rule) -> str:
    return "".join(f"{max(0, min(255, round(channel * 255))):02X}" for channel in rule.color)


def _border_size(rule: Rule) -> int:
    # Word 的边框宽度以 1/8 磅为单位；太细的线至少给 2（0.25 磅），否则看不见。
    return max(2, min(24, round(rule.width * 8)))


def _pick_rule(rules: list[Rule], pos: float, lo: float, hi: float) -> Rule | None:
    best: Rule | None = None
    for rule in rules:
        if abs(rule.pos - pos) > 1.5 or not _covers(rule, lo, hi):
            continue
        if best is None or rule.width > best.width:
            best = rule
    return best


def _sub(el, tag: str, **attrs: str):
    child = el.makeelement(f"{_W}{tag}", {})
    for key, value in attrs.items():
        child.set(f"{_W}{key}", value)
    el.append(child)
    return child


def _text_node(parent, text: str):
    node = parent.makeelement(f"{_W}t", {})
    if text != text.strip() or "  " in text:
        node.set(_XML_SPACE, "preserve")
    node.text = text
    parent.append(node)
    return node


def _run_xml(run: TextRun) -> object:
    """构造一个 w:r，字体/字号/颜色照抄 PDF。"""
    from docx.oxml import OxmlElement

    node = OxmlElement("w:r")
    rpr = _sub(node, "rPr")
    fonts = _sub(rpr, "rFonts")
    for attr in ("ascii", "hAnsi", "eastAsia", "cs"):
        fonts.set(f"{_W}{attr}", run.font)
    if run.bold:
        _sub(rpr, "b")
    _sub(rpr, "color", val=_hex_color(run.color))
    size = max(2, round(run.size * 2))
    _sub(rpr, "sz", val=str(size))
    _sub(rpr, "szCs", val=str(size))
    _text_node(node, run.text)
    return node


def _space_run(size: float) -> object:
    from docx.oxml import OxmlElement

    node = OxmlElement("w:r")
    rpr = _sub(node, "rPr")
    _sub(rpr, "sz", val=str(max(2, round(size * 2))))
    _sub(rpr, "szCs", val=str(max(2, round(size * 2))))
    _text_node(node, " ")
    return node


def _paragraph_xml(
    runs: list[TextRun],
    *,
    indent_pt: float,
    before_pt: float,
    line_pt: float,
    tabs: list[float] | None = None,
    align_right: bool = False,
    align_center: bool = False,
) -> object:
    """构造一个 w:p：缩进 + 段前距负责把文字放到 PDF 里的位置。"""
    from docx.oxml import OxmlElement

    paragraph = OxmlElement("w:p")
    ppr = _sub(paragraph, "pPr")
    if tabs:
        tab_node = _sub(ppr, "tabs")
        for position in tabs:
            _sub(tab_node, "tab", val="left", pos=str(int(position * TWIPS_PER_PT)))
    _sub(
        ppr,
        "spacing",
        before=str(max(0, int(before_pt * TWIPS_PER_PT))),
        line=str(max(20, int(line_pt * TWIPS_PER_PT))),
        lineRule="exact",
    )
    if not align_right and (indent_pt > 0.5 or align_center):
        _sub(ppr, "ind", left=str(int(max(0.0, indent_pt) * TWIPS_PER_PT)))
    if align_right:
        _sub(ppr, "jc", val="right")
    elif align_center:
        _sub(ppr, "jc", val="center")

    ordered = sorted(runs, key=lambda item: item.x0)
    for index, run in enumerate(ordered):
        if index:
            gap = run.x0 - ordered[index - 1].x1
            if gap > _TAB_GAP_PT:
                paragraph.append(OxmlElement("w:tab"))
            elif gap > 1.2:
                paragraph.append(_space_run(max(run.size, ordered[index - 1].size)))
        paragraph.append(_run_xml(run))
    return paragraph


def _cell_paragraphs(cell: Cell) -> list[object]:
    """把一个单元格里的文本按行分组，生成带定位信息的段落。"""
    if not cell.runs:
        return []
    if cell.vertical:
        run = cell.runs[0]
        # 竖排单元格里文字沿 y 方向排：缩进对应「距单元格上边」，段前距对应「距右边」。
        return [
            _paragraph_xml(
                [run],
                indent_pt=max(0.0, run.y0 - cell.y0),
                before_pt=max(0.0, cell.x1 - run.x1),
                line_pt=max(run.size * 1.1, 8.0),
            )
        ]

    paragraphs: list[object] = []
    cursor = cell.y0
    for line in _group_lines(cell.runs):
        line.sort(key=lambda item: item.x0)
        first = line[0]
        size = max(item.size for item in line)
        line_height = max(size * 1.18, 6.0)
        tabs: list[float] = []
        for index in range(1, len(line)):
            if line[index].x0 - line[index - 1].x1 > _TAB_GAP_PT:
                tabs.append(max(0.0, line[index].x0 - cell.x0))
        paragraphs.append(
            _paragraph_xml(
                line,
                indent_pt=max(0.0, first.x0 - cell.x0),
                before_pt=max(0.0, first.y0 - cursor - 0.25 * size),
                line_pt=line_height,
                tabs=tabs,
            )
        )
        cursor = max(cursor, first.y0 + line_height)
    return paragraphs


def _cell_xml(cell: Cell, column_span: int, horizontal: list[Rule], vertical: list[Rule]) -> object:
    from docx.oxml import OxmlElement

    tc = OxmlElement("w:tc")
    tcpr = _sub(tc, "tcPr")
    _sub(tcpr, "tcW", w=str(max(1, int((cell.x1 - cell.x0) * TWIPS_PER_PT))), type="dxa")
    if column_span > 1:
        _sub(tcpr, "gridSpan", val=str(column_span))

    borders = (
        ("top", _pick_rule(horizontal, cell.y0, cell.x0, cell.x1)),
        ("left", _pick_rule(vertical, cell.x0, cell.y0, cell.y1)),
        ("bottom", _pick_rule(horizontal, cell.y1, cell.x0, cell.x1)),
        ("right", _pick_rule(vertical, cell.x1, cell.y0, cell.y1)),
    )
    present = [(name, rule) for name, rule in borders if rule is not None]
    if present:
        node = _sub(tcpr, "tcBorders")
        for name, rule in present:
            _sub(
                node,
                name,
                val="single",
                sz=str(_border_size(rule)),
                space="0",
                color=_rule_hex(rule),
            )

    if cell.vertical:
        _sub(tcpr, "textDirection", val="tbRlV")
    _sub(tcpr, "vAlign", val="top")

    paragraphs = _cell_paragraphs(cell)
    if not paragraphs:
        tc.append(OxmlElement("w:p"))
    for paragraph in paragraphs:
        tc.append(paragraph)
    return tc


def _merge_empty_cells(cells: list[Cell], vertical: list[Rule]) -> list[Cell]:
    """把行内相邻的空单元格并成一格（只在没有竖线的边界上）。

    发票的「合计」行中间是空的；保留一排空单元格既无视觉意义，也会让下游
    「相邻重复单元格」检查误判成合并单元格展开。有竖线的边界不能并，否则会
    丢掉真实的分栏线。
    """
    result: list[Cell] = []
    for cell in cells:
        if result and not cell.runs and not result[-1].runs:
            previous = result[-1]
            if _pick_rule(vertical, cell.x0, previous.y0, previous.y1) is None:
                result[-1] = Cell(previous.x0, cell.x1, previous.y0, previous.y1)
                continue
        result.append(cell)
    return result


def _build_table(document, layout: PageLayout):
    """把 PageLayout 写成一张 Word 表格。

    网格边界必须保留**每一个**单元格边界（哪怕只差 0.1pt）：单元格靠边界值
    索引到网格列，提前合并近似值会让某个单元格找不到自己的列。
    """
    xs = sorted(
        {cell.x0 for row in layout.rows for cell in row.cells}
        | {cell.x1 for row in layout.rows for cell in row.cells}
    )
    table = document.add_table(rows=0, cols=len(xs) - 1)
    tbl = table._tbl
    tblpr = tbl.tblPr
    for child in list(tblpr):
        tblpr.remove(child)
    _sub(
        tblpr,
        "tblW",
        w=str(int((layout.region.x1 - layout.region.x0) * TWIPS_PER_PT)),
        type="dxa",
    )
    _sub(
        tblpr,
        "tblInd",
        w=str(max(0, int((layout.region.x0 - _MARGIN_LEFT) * TWIPS_PER_PT))),
        type="dxa",
    )
    borders = _sub(tblpr, "tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        _sub(borders, edge, val="none", sz="0", space="0", color="000000")
    _sub(tblpr, "tblLayout", type="fixed")
    margins = _sub(tblpr, "tblCellMar")
    for edge in ("top", "left", "bottom", "right"):
        _sub(margins, edge, w="0", type="dxa")

    grid = tbl.find(f"{_W}tblGrid")
    if grid is not None:
        for child in list(grid):
            grid.remove(child)
        for index in range(len(xs) - 1):
            _sub(grid, "gridCol", w=str(max(1, int((xs[index + 1] - xs[index]) * TWIPS_PER_PT))))

    for row in layout.rows:
        tr = tbl.makeelement(f"{_W}tr", {})
        trpr = _sub(tr, "trPr")
        _sub(
            trpr,
            "trHeight",
            val=str(max(1, int((row.y1 - row.y0) * TWIPS_PER_PT))),
            hRule="atLeast",
        )
        for cell in _merge_empty_cells(row.cells, layout.vertical):
            span = xs.index(cell.x1) - xs.index(cell.x0)
            tr.append(_cell_xml(cell, span, layout.horizontal, layout.vertical))
        tbl.append(tr)
    return table


def _add_spacer(document, height_pt: float) -> None:
    """插入一个极小的空段落，用来把后续内容推到指定 y。"""
    from docx.oxml import OxmlElement

    paragraph = document.add_paragraph()
    ppr = paragraph._p.get_or_add_pPr()
    _sub(
        ppr,
        "spacing",
        before=str(max(0, int(height_pt * TWIPS_PER_PT))),
        line="20",
        lineRule="exact",
    )
    run = OxmlElement("w:r")
    rpr = _sub(run, "rPr")
    _sub(rpr, "sz", val="2")
    _sub(rpr, "szCs", val="2")
    paragraph._p.append(run)


def _add_anchor(document, paragraph, image_path: Path, rect: Rect, behind: bool) -> None:
    """把图片按页面绝对坐标浮动锚定。"""
    from docx.oxml import OxmlElement
    from docx.shared import Pt

    run = paragraph.add_run()
    run.add_picture(str(image_path), width=Pt(rect.width), height=Pt(rect.height))
    drawing = run._r.find(f"{_W}drawing")
    if drawing is None:  # pragma: no cover - 防御
        return
    inline = drawing.find(f"{_WP}inline")
    if inline is None:  # pragma: no cover - 防御
        return
    anchor = OxmlElement("wp:anchor")
    for key, value in (
        ("distT", "0"),
        ("distB", "0"),
        ("distL", "0"),
        ("distR", "0"),
        ("simplePos", "0"),
        ("relativeHeight", str(251658240 + len(document.element.body.findall(f".//{_W}drawing")))),
        ("behindDoc", "1" if behind else "0"),
        ("locked", "0"),
        ("layoutInCell", "1"),
        ("allowOverlap", "1"),
    ):
        anchor.set(key, value)
    simple = OxmlElement("wp:simplePos")
    simple.set("x", "0")
    simple.set("y", "0")
    anchor.append(simple)
    for tag, position in (("wp:positionH", rect.x0), ("wp:positionV", rect.y0)):
        node = OxmlElement(tag)
        node.set("relativeFrom", "page")
        offset = OxmlElement("wp:posOffset")
        offset.text = str(int(position * EMU_PER_PT))
        node.append(offset)
        anchor.append(node)

    for tag in ("extent", "effectExtent"):
        child = inline.find(f"{_WP}{tag}")
        if child is not None:
            anchor.append(child)
    anchor.append(OxmlElement("wp:wrapNone"))
    for tag in ("docPr", "cNvGraphicFramePr"):
        child = inline.find(f"{_WP}{tag}")
        if child is not None:
            anchor.append(child)
    graphic = inline.find(f"{_A}graphic")
    if graphic is not None:
        anchor.append(graphic)
    drawing.remove(inline)
    drawing.append(anchor)


def _add_vertical_textbox(paragraph, run: TextRun, shape_id: int) -> None:
    """竖排文字（发票右侧「下载次数」）用旋转 90° 的文本框放置。"""
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls

    width = max(run.x1 - run.x0, run.size)
    height = max(run.y1 - run.y0, run.size)
    center_x = (run.x0 + run.x1) / 2
    center_y = (run.y0 + run.y1) / 2
    box_width, box_height = height, width
    offset_x = center_x - box_width / 2
    offset_y = center_y - box_height / 2
    size = max(2, round(run.size * 2))
    text = escape(run.text)
    xml = (
        f"<w:r {nsdecls('w', 'wp', 'a')} "
        'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">'
        "<w:drawing>"
        '<wp:anchor distT="0" distB="0" distL="0" distR="0" simplePos="0" '
        'relativeHeight="251662336" behindDoc="0" locked="0" layoutInCell="1" allowOverlap="1">'
        '<wp:simplePos x="0" y="0"/>'
        f'<wp:positionH relativeFrom="page"><wp:posOffset>'
        f"{int(offset_x * EMU_PER_PT)}</wp:posOffset></wp:positionH>"
        f'<wp:positionV relativeFrom="page"><wp:posOffset>'
        f"{int(offset_y * EMU_PER_PT)}</wp:posOffset></wp:positionV>"
        f'<wp:extent cx="{int(box_width * EMU_PER_PT)}" cy="{int(box_height * EMU_PER_PT)}"/>'
        '<wp:effectExtent l="0" t="0" r="0" b="0"/><wp:wrapNone/>'
        f'<wp:docPr id="{shape_id}" name="TextBox {shape_id}"/>'
        "<wp:cNvGraphicFramePr/>"
        "<a:graphic>"
        '<a:graphicData uri="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">'
        f'<wps:wsp><wps:cNvPr id="{shape_id}" name="TextBox {shape_id}"/><wps:cNvSpPr txBox="1"/>'
        "<wps:spPr>"
        f'<a:xfrm rot="5400000"><a:off x="0" y="0"/>'
        f'<a:ext cx="{int(box_width * EMU_PER_PT)}" cy="{int(box_height * EMU_PER_PT)}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/>'
        '<a:ln w="0"><a:noFill/></a:ln></wps:spPr>'
        "<wps:txbx><w:txbxContent><w:p><w:pPr>"
        '<w:spacing w:before="0" w:line="240" w:lineRule="auto"/>'
        "</w:pPr>"
        f'<w:r><w:rPr><w:rFonts w:ascii="{run.font}" w:hAnsi="{run.font}" '
        f'w:eastAsia="{run.font}" w:cs="{run.font}"/>'
        f'<w:color w:val="{_hex_color(run.color)}"/>'
        f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/></w:rPr>'
        f'<w:t xml:space="preserve">{text}</w:t></w:r></w:p></w:txbxContent></wps:txbx>'
        '<wps:bodyPr rot="0" vert="horz" wrap="none" lIns="0" tIns="0" rIns="0" bIns="0" '
        'anchor="t" anchorCtr="0"><a:noAutofit/></wps:bodyPr>'
        "</wps:wsp></a:graphicData></a:graphic></wp:anchor></w:drawing></w:r>"
    )
    paragraph._p.append(parse_xml(xml))


def _render_images(page, layout: PageLayout, folder: Path) -> list[tuple[Path, Rect, bool]]:
    """把需要保留的图片/矢量图形渲染成 PNG。"""
    pymupdf = load_pymupdf()
    rendered: list[tuple[Path, Rect, bool]] = []
    if not layout.images:
        return rendered
    clean = _render_without_text(page)
    try:
        for index, (rect, behind) in enumerate(layout.images):
            if rect.width < 2 or rect.height < 2:
                continue
            source = clean[0] if clean is not None else page
            clip = pymupdf.Rect(rect.x0, rect.y0, rect.x1, rect.y1)
            pixmap = source.get_pixmap(
                matrix=pymupdf.Matrix(_RENDER_ZOOM, _RENDER_ZOOM), clip=clip, alpha=True
            )
            if pixmap.width < 2 or pixmap.height < 2:
                continue
            path = folder / f"form_{page.number}_{index}.png"
            pixmap.save(str(path))
            rendered.append((path, rect, behind))
    finally:
        if clean is not None:
            clean.close()
    return rendered


def _render_without_text(page):
    """复制一份删掉文字层的页面，用于渲染「只含图形」的图片。"""
    pymupdf = load_pymupdf()
    try:
        document = pymupdf.open()
        document.insert_pdf(page.parent, from_page=page.number, to_page=page.number)
        target = document[0]
        target.add_redact_annot(target.rect)
        target.apply_redactions(
            text=getattr(pymupdf, "PDF_REDACT_TEXT_REMOVE", 1),
            graphics=getattr(pymupdf, "PDF_REDACT_LINE_ART_NONE", 0),
            images=getattr(pymupdf, "PDF_REDACT_IMAGE_NONE", 0),
        )
        return document
    except Exception:  # pragma: no cover - 渲染副本失败时退回原页
        return None


def _set_page(section, page) -> None:
    from docx.shared import Pt

    section.page_width = Pt(page.rect.width)
    section.page_height = Pt(page.rect.height)
    section.left_margin = Pt(_MARGIN_LEFT)
    section.right_margin = Pt(1.0)
    section.top_margin = Pt(_MARGIN_TOP)
    section.bottom_margin = Pt(0.0)
    section.header_distance = Pt(0.0)
    section.footer_distance = Pt(0.0)


def _set_columns(section, widths: Sequence[float]) -> None:
    """设置分栏宽度（磅）。"""
    from docx.oxml import OxmlElement

    sectpr = section._sectPr
    cols = sectpr.find(f"{_W}cols")
    if cols is None:
        cols = OxmlElement("w:cols")
        sectpr.append(cols)
    for child in list(cols):
        cols.remove(child)
    cols.set(f"{_W}num", str(len(widths)))
    cols.set(f"{_W}equalWidth", "0")
    cols.set(f"{_W}space", "0")
    for width in widths:
        col = OxmlElement("w:col")
        col.set(f"{_W}w", str(int(width * TWIPS_PER_PT)))
        col.set(f"{_W}space", "0")
        cols.append(col)


def _tiny_paragraph(document, *, column_break: bool = False):
    """插入 1 磅高的空段落；可选带分栏符。"""
    from docx.oxml import OxmlElement

    paragraph = document.add_paragraph()
    ppr = paragraph._p.get_or_add_pPr()
    _sub(ppr, "spacing", before="0", line="20", lineRule="exact")
    if column_break:
        run = OxmlElement("w:r")
        rpr = _sub(run, "rPr")
        _sub(rpr, "sz", val="2")
        _sub(rpr, "szCs", val="2")
        _sub(run, "br", type="column")
        paragraph._p.append(run)
    return paragraph


def _append_block(document, node) -> None:
    """把节点插到 body 末尾（sectPr 之前）。"""
    body = document.element.body
    sectpr = body.find(f"{_W}sectPr")
    if sectpr is not None:
        sectpr.addprevious(node)
    else:  # pragma: no cover - 正常文档一定有 sectPr
        body.append(node)


def _add_outside_paragraphs(
    document,
    runs: list[TextRun],
    *,
    start_y: float,
    indent_base: float,
    align_right: bool = False,
    center_width: float | None = None,
) -> list:
    """把表格外的文字按坐标写成段落，返回新建的段落对象。

    `center_width` 给出当前栏宽时，段落用 `jc=center` 居中：把左缩进当作
    「居中点的偏移」——中心点 = (栏宽 + 左缩进) / 2，从而既满足 Word 的居中
    语义，又能落在 PDF 里的标题中心。
    """
    from docx.text.paragraph import Paragraph

    cursor = start_y
    paragraphs: list = []
    for line in _group_lines(runs):
        line.sort(key=lambda item: item.x0)
        size = max(item.size for item in line)
        line_height = max(size * 1.18, 6.0)
        tabs: list[float] = []
        for index in range(1, len(line)):
            if line[index].x0 - line[index - 1].x1 > _TAB_GAP_PT:
                tabs.append(max(0.0, line[index].x0 - indent_base))
        indent = max(0.0, line[0].x0 - indent_base)
        if center_width:
            line_center = (line[0].x0 + line[-1].x1) / 2 - indent_base
            indent = max(0.0, 2 * line_center - center_width)
        node = _paragraph_xml(
            line,
            indent_pt=indent,
            before_pt=max(0.0, line[0].y0 - cursor - 0.25 * size),
            line_pt=line_height,
            tabs=tabs,
            align_right=align_right,
            align_center=center_width is not None,
        )
        _append_block(document, node)
        paragraphs.append(Paragraph(cast(Any, node), document._body))
        cursor = max(cursor, line[0].y0 + line_height)
    return paragraphs


def _split_header(runs: list[TextRun]) -> tuple[list[TextRun], list[TextRun], list[TextRun]]:
    """把表格上方的文字分到「标题 / 标签 / 数值」三栏。"""
    title: list[TextRun] = []
    labels: list[TextRun] = []
    values: list[TextRun] = []
    for run in runs:
        if run.x0 < 430:
            title.append(run)
        elif run.x0 < 481:
            labels.append(run)
        else:
            values.append(run)
    return title, labels, values


def _write_page(document, page, layout: PageLayout) -> None:
    """写一页：三栏页眉 + 单栏正文（表格 + 页脚）。"""
    from docx.enum.section import WD_SECTION

    section = document.sections[-1]
    _set_page(section, page)
    _set_columns(section, _HEADER_COLUMNS)

    above = [run for run in layout.outside if run.center_y < layout.region.y0]
    below = [run for run in layout.outside if run.center_y >= layout.region.y0 and not run.vertical]
    vertical = [run for run in layout.outside if run.vertical]
    title, labels, values = _split_header(above)

    # 第一栏：标题（用居中语义 + 缩进偏移，落回 PDF 里的标题中心）。
    title_paragraphs = _add_outside_paragraphs(
        document,
        title,
        start_y=_MARGIN_TOP,
        indent_base=_MARGIN_LEFT,
        center_width=_HEADER_COLUMNS[0],
    )
    anchor_paragraph = title_paragraphs[0] if title_paragraphs else _tiny_paragraph(document)

    _tiny_paragraph(document, column_break=True)
    _add_outside_paragraphs(
        document,
        labels,
        start_y=_MARGIN_TOP,
        indent_base=_HEADER_COLUMNS[0] + _MARGIN_LEFT,
        align_right=True,
    )
    _tiny_paragraph(document, column_break=True)
    _add_outside_paragraphs(
        document,
        values,
        start_y=_MARGIN_TOP,
        indent_base=_MARGIN_LEFT + _HEADER_COLUMNS[0] + _HEADER_COLUMNS[1],
    )

    # 页眉三栏结束，切回单栏写表格。
    document.add_section(WD_SECTION.CONTINUOUS)
    _set_columns(document.sections[-1], (581.9,))
    # 分节符段落本身有行高，压到 1 磅，避免把表格往下推。
    if document.paragraphs:
        ppr = document.paragraphs[-1]._p.get_or_add_pPr()
        _sub(ppr, "spacing", before="0", line="20", lineRule="exact")
    _add_spacer(document, max(0.0, layout.region.y0 - 58.0))

    _build_table(document, layout)

    below_paragraphs = _add_outside_paragraphs(
        document,
        below,
        start_y=layout.region.y1,
        indent_base=_MARGIN_LEFT,
    )
    if not below_paragraphs:
        # Word 要求表格后面不能直接跟 sectPr，补一个 1 磅空段落。
        _tiny_paragraph(document)

    folder = Path(tempfile.mkdtemp(prefix="form-img-"))
    for path, rect, behind in _render_images(page, layout, folder):
        _add_anchor(document, anchor_paragraph, path, rect, behind)
    for index, run in enumerate(vertical):
        _add_vertical_textbox(anchor_paragraph, run, 9000 + page.number * 10 + index)


def _looks_like_form_page(page) -> bool:
    text = page.get_text("text")
    if not any(hint in text for hint in _INVOICE_HINTS):
        return False
    horizontal, vertical = _collect_rules(page)
    return _table_region(horizontal, vertical, page) is not None


def looks_like_form_document(path: Path) -> bool:
    """文档是否适合走「按坐标重建」：票据关键词 + 表格型页面。"""
    pymupdf = load_pymupdf()
    document = pymupdf.open(str(path))
    try:
        if document.page_count == 0 or document.page_count > _MAX_FORM_PAGES:
            return False
        return all(_looks_like_form_page(page) for page in document)
    finally:
        document.close()


def convert_form_document(context) -> None:
    """把票据型 PDF 按坐标重建为 DOCX。"""
    from docx import Document
    from docx.enum.section import WD_SECTION

    pymupdf = load_pymupdf()
    document = pymupdf.open(str(context.source_path))
    try:
        if getattr(document, "needs_pass", False):
            raise ConversionError("该 PDF 已加密，无法直接转换；请先解密")
        docx = Document()
        for index, page in enumerate(document):
            context.abort_if_requested()
            layout = _build_layout(page)
            if layout is None:
                raise ConversionError("页面结构无法按表单重建")
            if index:
                _set_page(docx.add_section(WD_SECTION.NEW_PAGE), page)
            _write_page(docx, page, layout)
            context.progress((index + 1) * 100 / document.page_count)
        stream = io.BytesIO()
        docx.save(stream)
        context.target_path.write_bytes(stream.getvalue())
    finally:
        document.close()


__all__: Sequence[str] = ("convert_form_document", "looks_like_form_document")
