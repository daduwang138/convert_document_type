"""票据页面几何提取：框线、文本行、表格带与单元格布局。"""

from __future__ import annotations

import re
from collections.abc import Sequence

from .form_layout_types import (
    _LONG_RULE_HEIGHT_RATIO,
    _LONG_RULE_WIDTH_RATIO,
    _MIN_REGION_AREA_RATIO,
    _ROW_OVERLAP_RATIO,
    Cell,
    PageLayout,
    Rect,
    Row,
    Rule,
    TextRun,
)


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


def _rule_from_segment(p1, p2, color, width: float, style: str = "single") -> Rule | None:
    dx = abs(p2.x - p1.x)
    dy = abs(p2.y - p1.y)
    if dy <= 1.0 and dx >= 6.0:
        return Rule(True, (p1.y + p2.y) / 2, min(p1.x, p2.x), max(p1.x, p2.x), color, width, style)
    if dx <= 1.0 and dy >= 6.0:
        return Rule(False, (p1.x + p2.x) / 2, min(p1.y, p2.y), max(p1.y, p2.y), color, width, style)
    return None


def _dash_style(raw: object) -> str:
    """把 PDF 的 dash 参数映射为 Word 边框样式，保留虚/点线语义。"""
    if not raw:
        return "single"
    text = str(raw).strip()
    if not text or text.startswith("[]"):
        return "single"
    bracket = text.find("[")
    close = text.find("]", bracket + 1)
    if bracket < 0 or close < 0:
        return "single"
    numbers = [float(value) for value in re.findall(r"-?\d+(?:\.\d+)?", text[bracket + 1 : close])]
    if not numbers or max(numbers) <= 0:
        return "single"
    # PDF dash 数组第一项是实线段长度；点线常见「短 dash + 较大间隔」
    # （如 [0 2.25]、[0.5 3]），不能按整个周期/最大间隔判成虚线。
    if numbers[0] <= 1.5:
        return "dotted"
    return "dashed"


def _opacity(value: object) -> float:
    """读取 PyMuPDF 的透明度字段；缺省视为完全不透明。"""
    if value is None:
        return 1.0
    try:
        return max(0.0, min(1.0, float(str(value))))
    except (TypeError, ValueError):
        return 1.0


def _is_dark(color: object) -> bool:
    if not isinstance(color, (tuple, list)) or len(color) < 3:
        return False
    try:
        red, green, blue = (float(value) for value in color[:3])
    except (TypeError, ValueError):
        return False
    return (red + green + blue) / 3 <= 0.65


def _collect_rules(page) -> tuple[list[Rule], list[Rule]]:
    """提取全部水平/垂直框线，并把同一条线上的碎片合并。

    只把真正带描边的线/矩形当成框线；填充色块（表格白底）不是线。
    极细的深色填充矩形视为实线（部分发票用填充矩形画分隔线）。
    """
    horizontal: list[Rule] = []
    vertical: list[Rule] = []
    for drawing in page.get_drawings():
        stroke = drawing.get("color")
        fill = drawing.get("fill")
        stroke_opacity = _opacity(drawing.get("stroke_opacity"))
        fill_opacity = _opacity(drawing.get("fill_opacity"))
        width = float(drawing.get("width") or 0.5)
        style = _dash_style(drawing.get("dashes"))
        items = drawing.get("items", [])
        has_stroke = stroke is not None and stroke_opacity > 0.01
        if has_stroke or "type" not in drawing:
            color = tuple(stroke) if has_stroke else (0.0, 0.0, 0.0)
            for item in items:
                kind = item[0]
                if kind == "l":
                    rule = _rule_from_segment(item[1], item[2], color, width, style)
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
                        rule = _rule_from_segment(start, end, color, width, style)
                        if rule is not None:
                            (horizontal if rule.horizontal else vertical).append(rule)
            continue
        if fill_opacity <= 0.01 or not _is_dark(fill):
            continue
        for item in items:
            if item[0] != "re":
                continue
            rect = item[1]
            x0, x1 = min(rect.x0, rect.x1), max(rect.x0, rect.x1)
            y0, y1 = min(rect.y0, rect.y1), max(rect.y0, rect.y1)
            fill_width = min(x1 - x0, y1 - y0)
            if fill_width <= 0 or fill_width > 2.5:
                continue
            if y1 - y0 <= 2.5 and x1 - x0 >= 6.0:
                horizontal.append(
                    Rule(True, (y0 + y1) / 2, x0, x1, tuple(fill), fill_width, "single")
                )
            elif x1 - x0 <= 2.5 and y1 - y0 >= 6.0:
                vertical.append(
                    Rule(False, (x0 + x1) / 2, y0, y1, tuple(fill), fill_width, "single")
                )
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
        owner = target if target.length >= rule.length else rule
        merged[merged.index(target)] = Rule(
            target.horizontal,
            target.pos,
            start,
            end,
            owner.color,
            max(target.width, rule.width),
            owner.style,
        )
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
        if len(bounds) == 1 and len(rows) > 1:
            # 单列表格里没有框线的连续文本行属于同一个逻辑单元格：
            # 合并成一行多段，否则 Word 会为每行画表格网格线，源 PDF 并没有这些线。
            return [
                Row(
                    top,
                    bottom,
                    [Cell(bounds[0][0], bounds[0][1], top, bottom, runs=list(runs))],
                )
            ]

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
