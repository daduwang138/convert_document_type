"""按框线（ruling lines）重建表格：先找横竖线，再把 OCR 文本块落进网格。

`image_table.build_matrix` 只靠文本框做投影聚类，遇到「跨行单元格」就散架：
一个段落型单元格被 OCR 切成三四行文本块，投影法把它当成三四个独立行，
于是 22 格的表被重建成 59 格，单元格级 CER 直接飙到 0.83。表格明明有框线，
只是之前没用上。

这里的做法和 WPS / 商业 OCR 里的「有线表格」分支一致：

1. 灰度二值化成 1-bit 图（一字节 8 个像素），逐行找「连续黑字节」够长的位置 → 横线；
   把图转置（``Image.TRANSPOSE``，C 实现）后同样扫一遍 → 竖线；
2. 相邻的线合并成一条（去掉双线边框的粗细），太粗的黑块是底纹/图片，丢弃；
3. 取最长横线的跨度作为表格左右边界，保留与之重叠的横线；
   再保留落在该范围内、纵向重叠足够的竖线，得到 xs / ys 网格；
4. 每个文本块按中心点落格，同格多行按 (y, x) 拼接——跨行单元格因此合成一格。

**必须在原分辨率上扫**：200 dpi 的 0.5 pt 细线只有 1.4 像素宽，先缩图会把线抹成
浅灰（实测缩到长边 700 后一根线都扫不到，一格都建不出来）。
没有框线的表格（三线表、纯排版表格）返回 None，由调用方回退到投影聚类。
纯 PIL 实现，不引入 numpy / OpenCV。
"""

from __future__ import annotations

import io
import math
import re
from dataclasses import dataclass, field

from PIL import Image, ImageFilter

from .image_table import CellText, TableLayout, normalize_text

# 灰度阈值：低于它算「墨」。
INK_THRESHOLD = 160
# 软阈值只用来补「浅灰行线」：这类线在 160 下整条扫不到，会把两行并成一行。
SOFT_INK_THRESHOLD = 200
# 低清缩放/JPEG 压缩后的浅灰框线可能在 200 阈值下仍断续；只在常规扫描失败且
# 高阈值确实多出大量长直线时作为兜底，避免正常页面把浅底纹误判成表格。
FAINT_INK_THRESHOLD = 220
# 一条线的最短长度占图宽/图高的比例。
MIN_H_RUN_RATIO = 0.20
MIN_V_RUN_RATIO = 0.08
# 原始竖段扫描下限：竖线跨行合并区只有半页高（约 100–180px），再被横线交点
# 小白点切成两段，若直接按 MIN_V_RUN_RATIO 过滤会在分组前就丢掉整条列线。
# 先按 2% 页高收短段，交给 _group_parallel 桥接 ≤6px 断口，再由 detect_grid
# 的 tall 门槛（0.04 页高）筛真实列线。
MIN_V_SEGMENT_RATIO = 0.02
# 线宽上限（像素）：更粗的黑块是图片/底纹，不是线。
MAX_LINE_THICKNESS = 6
# 网格规模上限，超过就认为找错了。31 行 × 8 列的成绩表是 248 格，仍属正常表单。
MAX_CELLS = 480
# 网格尺寸门槛：列太少多半是正文双栏/页面边框，列太多是把多张表（或竖排表头）
# 并成了一张。合并区错位的复杂表会把各行竖线位置并成更多逻辑列：实测 A3 试卷
# 分析表每行最多 6–7 列，但交错合并后并集是 14 列（上下信息栏 / 成绩分布 7 列 /
# 签章栏 3 列），按 12 列上限会整张丢弃并退回错误投影，故放宽到 16。
MIN_COLUMNS = 3
MAX_COLUMNS = 16
MIN_ROWS = 3
# 倾斜纠正的下限：小于这个角度不值得旋转（也不该在这里兜底）。
MIN_SKEW = 0.2
# 一页多表时按竖线纵向区间切段：短于页高这个比例的段当作线的小毛刺忽略。
SEGMENT_MIN_RATIO = 0.03
# 上下相邻两段的竖线集合重合度低于它，就认为换了张表（病历表单 11 列 vs 8 列）。
SEGMENT_OVERLAP_RATIO = 0.5
# 相邻列边界间距超过「中位列宽」的多少倍时，认为中间漏了线、均分补回。
FILL_GAP_RATIO = 2.2
# 一次拼图最多拼多少格：22×4=88 格、长文本格 300 px 宽的表拼出来两万多像素，
# OCR 直接读崩（云计算白皮书 p59 实测 5.60% → 82%）。
MAX_STRIP_CELLS = 24
# 拼图太宽会被 OCR 引擎按 max_side_len 缩成细线（高度只剩几像素），既认不准又白花
# 一次整页推理；超过该宽度直接放弃 refine，退回原网格矩阵。
MAX_REFINE_STRIP_WIDTH = 4096
# 拼图里仍没认到的格子逐格重认。精度优先：宁可多认几格，也不让窄格留着空格
# （单格重认约 50 ms，一页表顶多几十格，代价可以接受）。
MAX_CELL_RETRY = 32
# 矩阵非空时，对空格逐格补认的上限。只填空格，稳赚不赔但会多花 OCR 调用。
MAX_BLANK_FILL = 24
# 逐格重认的字数相对原块不能掉到这个比例以下（掉了就是坏图上丢了字）。
REFINE_MIN_GAIN = 0.6
# 格与格之间的留白占格高的比例：Windows OCR 按行聚合，留窄了会把两格连成一块。
STRIP_GAP_RATIO = 0.35


@dataclass(frozen=True)
class _TableBuild:
    """内部结果：归约矩阵给旧 API，版面矩阵给需要保留列宽/行高的落版器（Word）。"""

    matrix: list[list[str]] = field(default_factory=list)
    merges: tuple[tuple[int, int, int, int], ...] = ()
    layout: TableLayout | None = None


# 数字区间（分数段 60-69 / 页码区间等）；区间倒挂说明 OCR 读错了字序。
_RANGE_PATTERN = re.compile(r"^(\d+)\s*[-~—–]\s*(\d+)$")


def _complete_row_segments(
    image: Image.Image,
    threshold: int,
    xs: list[float],
    ys: list[float],
    h_lines: list[tuple[float, int, int]],
) -> list[tuple[float, int, int]]:
    """补齐行边界上被截短的横线段（只围绕已有行边界找，不新增行）。

    ``_scan_lines`` 只收长度 ≥ 20% 图宽的横线。表单里某一条行线常常只画在合并列
    （或窄列）内部：A3 试卷表「人数 / 百分比」之间的行线只有标签列 300 px（13% 图宽），
    而且右半段比左半段高 5 px、被竖线交点断开，于是整段被过滤掉；并查集
    :func:`_cell_groups` 找不到这条分隔线，就把「人数」「百分比」并成一个跨两行的
    合并单元格。这里在每个已检出的行边界上下容差内扫短横段，只采信**两端对齐列线、
    且覆盖某个整格过半宽度**的段；文字笔画既不会整齐卡在列线两端，也串不成整格宽。
    """
    if len(xs) < 2 or len(ys) < 3:
        return h_lines
    widths = [xs[index + 1] - xs[index] for index in range(len(xs) - 1)]
    positive = sorted(width for width in widths if width > 0)
    if not positive:
        return h_lines
    median_width = positive[len(positive) // 2]
    # 至少要有一格的四成宽，避免把文字笔画当行线；按 1-bit 字节粒度向下取整。
    min_px = max(24.0, median_width * 0.4)
    minimum = max(2, int(min_px // 8))
    tolerance = max((xs[-1] - xs[0]) * 0.01, 4.0)
    align_tolerance = max((xs[-1] - xs[0]) * 0.004, 4.0)
    data, width, height, stride = _binary(image, threshold)
    if width < 40 or height < 40 or stride == 0:
        return h_lines

    def near_boundary(value: float) -> bool:
        return any(abs(value - x) <= align_tolerance for x in xs)

    extra: list[tuple[float, int, int]] = []
    for index in range(1, len(ys) - 1):
        boundary = ys[index]
        gap_up = boundary - ys[index - 1]
        gap_down = ys[index + 1] - boundary
        band = min(tolerance, gap_up * 0.5, gap_down * 0.5)
        if band <= 0:
            continue
        top = max(0, int(boundary - band))
        bottom = min(height, int(boundary + band) + 1)
        spans: list[tuple[float, int, int]] = []
        for row in range(top, bottom):
            line = data[row * stride : (row + 1) * stride]
            for start, end in _runs(line, minimum):
                spans.append((float(row), start * 8, min(end * 8, width)))
        if not spans:
            continue
        for _, start, end in _group_parallel(spans):
            if end - start < min_px or not (near_boundary(start) and near_boundary(end)):
                continue
            covers_cell = any(
                min(end, xs[column + 1]) - max(start, xs[column])
                >= (xs[column + 1] - xs[column]) * 0.5
                for column in range(len(xs) - 1)
            )
            if covers_cell:
                extra.append((float(boundary), int(start), int(end)))
    if not extra:
        return h_lines
    seen = set(h_lines)
    return [*h_lines, *(item for item in extra if item not in seen)]


@dataclass(frozen=True)
class TableGrid:
    """一页里检出的一组网格（原图像素坐标）。

    ``h_lines`` / ``v_lines`` 保留每条线的实际跨度：合并单元格就是
    「某一段边界上没有线」，靠它们把相邻格子并成一格。
    """

    xs: list[float]
    ys: list[float]
    left: float
    right: float
    top: float
    bottom: float
    h_lines: tuple[tuple[float, int, int], ...] = ()
    v_lines: tuple[tuple[float, int, int], ...] = ()

    @property
    def rows(self) -> int:
        return max(len(self.ys) - 1, 0)

    @property
    def columns(self) -> int:
        return max(len(self.xs) - 1, 0)


def _binary(image: Image.Image, threshold: int = INK_THRESHOLD) -> tuple[bytes, int, int, int]:
    """二值化成 1-bit 并返回 (字节, 宽, 高, 每行字节数)。"""
    bitmap = image.convert("L").point(lambda value: 0 if value < threshold else 255, "1")
    width, height = bitmap.size
    data = bitmap.tobytes()
    stride = len(data) // height if height else 0
    return data, width, height, stride


def _runs(line: bytes, minimum: int) -> list[tuple[int, int]]:
    """一行里长度 ≥ minimum 字节的连续黑段（返回字节下标区间）。"""
    spans: list[tuple[int, int]] = []
    start = -1
    for index, value in enumerate(line):
        if value == 0:
            if start < 0:
                start = index
        elif start >= 0:
            if index - start >= minimum:
                spans.append((start, index))
            start = -1
    if start >= 0 and len(line) - start >= minimum:
        spans.append((start, len(line)))
    return spans


def _scan(data: bytes, width: int, height: int, stride: int, minimum: int):
    """逐行扫长黑段，返回 (行号, 起像素, 止像素)。"""
    spans: list[tuple[float, int, int]] = []
    for row in range(height):
        line = data[row * stride : (row + 1) * stride]
        for start, end in _runs(line, minimum):
            spans.append((float(row), start * 8, min(end * 8, width)))
    return spans


def _group_parallel(spans: list[tuple[float, int, int]]) -> list[tuple[float, int, int]]:
    """把位置相邻的候选线合并成一条：返回 (位置, 起, 止)。

    只合并**重叠/紧邻**的线段：同一 x 上「框线上半段 + 下半段」中间断开一格时，
    那是跨列合并单元格的真实缺口（竖线在内侧行缺失），不能按位置相近拼成一整条，
    否则合并区会被误判成有分隔线，跨列文本会被切开。
    """
    bands: list[list[tuple[float, int, int]]] = []
    for span in sorted(spans):
        if bands and span[0] - bands[-1][0][0] <= MAX_LINE_THICKNESS:
            bands[-1].append(span)
        else:
            bands.append([span])
    merged: list[tuple[float, int, int]] = []
    for band in bands:
        # 同一粗线宽内的多条扫描行区间按「起止」合并：某一列只扫到下半段、
        # 相邻列扫到整段时取并集；上下两段真正断开的则保持两段。
        anchor = band[0][0]
        pieces: list[tuple[int, int]] = []
        for start, end in sorted((start, end) for _, start, end in band):
            # 线宽范围内允许 ≤18px 断口（3×线宽）：4px 的横竖线交点白点经
            # 1-bit 按字节「全黑才算黑」取整后，两端各被裁掉最多 7px，实测放大到
            # 16px；真实合并单元格缺口是一整行高（≥行高，A3 表约 90px），不会被误连。
            if pieces and start <= pieces[-1][1] + MAX_LINE_THICKNESS * 3:
                pieces[-1] = (pieces[-1][0], max(pieces[-1][1], end))
                continue
            pieces.append((start, end))
        merged.extend((anchor, start, end) for start, end in pieces)
    return sorted(merged)


def _scan_lines(
    image: Image.Image, threshold: int = INK_THRESHOLD, horizontal_only: bool = False
) -> tuple[list[tuple[float, int, int]], list[tuple[float, int, int]], int, int]:
    """扫出（合并后的）横线、竖线与图宽高。

    ``horizontal_only`` 只算横线（关掉转置扫描），给「软阈值补行线」用。

    同一页在单表/多表/浅灰兜底之间会以相同阈值反复扫整幅图；扫描结果只取决于图像
    像素与阈值，缓存到图像对象上（图像不原地修改），避免重复的 1-bit 二值与转置。
    """
    cache = getattr(image, "_rg_scan_cache", None)
    key = (threshold, horizontal_only)
    if cache is not None and key in cache:
        horizontal, vertical, width, height = cache[key]
        return list(horizontal), list(vertical), width, height
    data, width, height, stride = _binary(image, threshold)
    if width < 40 or height < 40 or stride == 0:
        horizontal, vertical = [], []
    else:
        horizontal = _group_parallel(
            _scan(data, width, height, stride, max(2, int(width * MIN_H_RUN_RATIO / 8)))
        )
        if horizontal_only:
            vertical = []
        else:
            transposed = Image.frombytes("1", (width, height), data).transpose(
                Image.Transpose.TRANSPOSE
            )
            # 转置图的宽是原图的高，1-bit 每行 ceil(w/8) 字节；用 len//height 会在不能整除时
            # 差一个字节，整张图的行错位、竖线一条都扫不到（可信数据空间 p54 就是这样）。
            transposed_stride = (transposed.width + 7) // 8
            vertical = _group_parallel(
                _scan(
                    transposed.tobytes(),
                    transposed.width,
                    transposed.height,
                    transposed_stride,
                    max(2, int(height * MIN_V_SEGMENT_RATIO / 8)),
                )
            )
    if cache is None:
        cache = {}
        try:
            image._rg_scan_cache = cache  # type: ignore[attr-defined]
        except Exception:  # 只读/代理图像无法挂缓存时照常返回
            cache = None
    if cache is not None:
        cache[key] = (tuple(horizontal), tuple(vertical), width, height)
    return horizontal, vertical, width, height


def _adaptive_faint_threshold(image: Image.Image) -> int:
    """近白底的浅灰扫描件：按纸张底色自适应提高软阈值，最高 242。

    JPEG/WPS 导出的白底扫描件框线常在灰度 225–240，220 阈值下一根都扫不到；
    但不能拉到 244 以上：实测 254 白底表头文字的抗锯齿边缘会在 244 串成假行线，
    把 31 行成绩表切成 33 行。243 以下干净，取 242 留一档余量。
    取纸张底色（直方图峰值）往下 10 级，纸张越白阈值越高，背景偏灰时自动收紧。
    """
    histogram = image.convert("L").histogram()
    background = max(range(200, 256), key=lambda value: histogram[value])
    if histogram[background] < image.width * image.height * 0.1:
        return FAINT_INK_THRESHOLD
    return max(FAINT_INK_THRESHOLD, min(242, background - 10))


def _has_faint_line_signal(image: Image.Image, threshold: int = FAINT_INK_THRESHOLD) -> bool:
    """常规阈值漏线、但更高阈值能恢复成组框线时返回 True。"""
    hard_h, hard_v, _, _ = _scan_lines(image, INK_THRESHOLD)
    faint_h, faint_v, _, _ = _scan_lines(image, threshold)
    if len(faint_h) < 4 or len(faint_v) < 4:
        return False
    return (len(faint_h) - len(hard_h) >= 6) or (len(faint_v) - len(hard_v) >= 4)


def _segments(
    vertical: list[tuple[float, int, int]], height: int
) -> list[tuple[int, int, list[float]]]:
    """沿 y 扫「活跃竖线集合」，把一页切成若干上下叠放的表格。

    一页常有多张框线表（病历表单是 11 列 + 8 列 + 2×2 三张），整页扫出来的 xs
    是三条边界的并集：11 列的表加 8 列的表凑成 15 列，超出 :data:`MAX_COLUMNS`
    直接判「找错了」，一张都建不出来。按竖线纵向区间分段后各算各的。
    """
    events: list[tuple[int, int, float]] = []
    for x, start, end in vertical:
        events.append((start, 1, x))
        events.append((end, -1, x))
    events.sort()
    active: set[float] = set()
    spans: list[tuple[int, int, frozenset[float]]] = []
    last_y: int | None = None
    for y, delta, x in events:
        if last_y is not None and y > last_y and active:
            spans.append((last_y, y, frozenset(active)))
        if delta > 0:
            active.add(x)
        else:
            active.discard(x)
        last_y = y

    floor = height * SEGMENT_MIN_RATIO
    merged: list[list] = []
    for top, bottom, xs in spans:
        if merged:
            previous = merged[-1][2]
            union = previous | xs
            similar = len(previous & xs) / max(len(union), 1) >= SEGMENT_OVERLAP_RATIO
            if similar:
                merged[-1][1] = max(merged[-1][1], bottom)
                merged[-1][2] = union
                continue
        merged.append([top, bottom, set(xs)])
    return [(item[0], item[1], sorted(item[2])) for item in merged if item[1] - item[0] >= floor]


def _column_gap_from_cells(
    cells: list[CellText], left: float, right: float, top: float, bottom: float
) -> list[float] | None:
    """竖线没检出时，用文本块的 x 分布把列拍出来（2 列签章区这类小表）。

    病历表单底部的「药师签名：| 日期：」是 2×2 小表，段里只扫到外框两条竖线，
    `MIN_COLUMNS=3` 直接判无效，那 3 个格在评测里全算错。这类表没有列线可依，
    但同一列的文字 x 中心是聚在一起的，按间距切开就是列。
    """
    centres = sorted(
        (cell.bbox[0] + cell.bbox[2]) / 2
        for cell in cells
        if cell.text.strip()
        and left <= (cell.bbox[0] + cell.bbox[2]) / 2 <= right
        and top <= (cell.bbox[1] + cell.bbox[3]) / 2 <= bottom
    )
    if len(centres) < 2:
        return None
    gaps = [centres[index + 1] - centres[index] for index in range(len(centres) - 1)]
    typical = sorted(gaps)[len(gaps) // 2]
    if typical <= 0:
        return None
    breaks = [
        (centres[index] + centres[index + 1]) / 2
        for index in range(len(centres) - 1)
        if gaps[index] > max(typical * 3, (right - left) * 0.15)
    ]
    edges = [left, *breaks, right]
    return edges if len(edges) >= 3 else None


def _add_soft_rows(
    ys: list[float],
    soft_horizontal: list[tuple[float, int, int]],
    left: float,
    right: float,
    height: int,
) -> tuple[list[float], list[tuple[float, int, int]]]:
    """用浅灰线把「高得异常的行带」切开；返回新的行边界与被采信的软线。"""
    if len(ys) < 2:
        return ys, []
    spans = [ys[index + 1] - ys[index] for index in range(len(ys) - 1)]
    # 行数少时取偏小的那个当基准：`[53, 324]` 的中位数按大值算就永远触发不了。
    typical = sorted(spans)[(len(spans) - 1) // 2]
    if typical <= 0:
        return ys, []
    extra: list[tuple[float, int, int]] = []
    for index, span in enumerate(spans):
        if span <= typical * 1.5:
            continue
        top, bottom = ys[index], ys[index + 1]
        margin = max(span * 0.10, typical * 0.4)
        for line in soft_horizontal:
            y, x0, x1 = line
            if not (top + margin < y < bottom - margin):
                continue
            if x1 - x0 < (right - left) * 0.6:
                continue
            extra.append(line)
    if not extra:
        return ys, []
    merged = _dedupe([*ys, *[line[0] for line in extra]], max(height * 0.006, 2.0))
    return merged, extra


def _rows_uniform(ys: list[float]) -> bool:
    """行高是否均匀（最宽不超过最窄的 1.8 倍）。

    空白表单往往只有表头一行有字、数据行全空，按「空行占比」判假网格会把整张表丢掉。
    真正该防的是「假线把内容挤到少数行」——那种网格的行高一定极不均匀。
    """
    spans = [ys[index + 1] - ys[index] for index in range(len(ys) - 1)]
    spans = [span for span in spans if span > 0]
    if not spans:
        return False
    return max(spans) <= min(spans) * 1.8


def _merge_ghosts(xs: list[float]) -> list[float]:
    """把「同一条线的重影」并成一条。

    摆正倾斜扫描件时 PIL 用双三次插值重采样，1 px 线会被摊成相邻两条浅线
    （病历 p9 摆正后 581 变成 573 与 596）。两条并列的竖线会让列数翻倍、每格落空，
    所以相邻间距不到中位列宽 30% 的一律取中点合并。
    """
    if len(xs) < 3:
        return xs
    widths = sorted(xs[index + 1] - xs[index] for index in range(len(xs) - 1))
    typical = widths[len(widths) // 2]
    if typical <= 0:
        return xs
    merged = [xs[0]]
    for value in xs[1:]:
        if value - merged[-1] < typical * 0.3:
            merged[-1] = (merged[-1] + value) / 2
            continue
        merged.append(value)
    return merged


def _grid_from_segment(
    top: int,
    bottom: int,
    xs_raw: list[float],
    vertical: list[tuple[float, int, int]],
    horizontal: list[tuple[float, int, int]],
    width: int,
    height: int,
    cells: list[CellText] | None = None,
    soft_horizontal: list[tuple[float, int, int]] | None = None,
    image: Image.Image | None = None,
    threshold: int = INK_THRESHOLD,
) -> TableGrid | None:
    """一段竖线 → 一个网格；段内按列宽中位数把漏掉的列线补回来。"""
    raw = _merge_ghosts(_dedupe(xs_raw, max(width * 0.008, 2.0)))
    xs = _fill_gaps(raw)
    if len(xs) - 1 < MIN_COLUMNS and cells:
        # 小表兜底：外框竖线在、列线没检出，就按文本 x 分布切列。
        guessed = _column_gap_from_cells(cells, xs[0], xs[-1], top, bottom)
        if guessed is not None:
            xs = guessed
    columns = len(xs) - 1
    if columns < 2 or columns > MAX_COLUMNS:
        return None
    left, right = xs[0], xs[-1]
    cell_width = (right - left) / columns
    kept_h = [
        item
        for item in horizontal
        if top - height * 0.01 <= item[0] <= bottom + height * 0.01
        and item[2] - item[1] >= cell_width * 0.4
    ]
    # 段本身的上下沿就是表格的行边界（签章区只有中间一条横线）。
    ys = _dedupe([top, *[item[0] for item in kept_h], bottom], max(height * 0.006, 2.0))
    # 浅灰细线（灰度 160–200）在 INK_THRESHOLD=160 下整条扫不到，一段里就会出现
    # 一个高得离谱的行带——病历签章区「药师建议：」与「药师签名：」因此被并成一格。
    # 只有行高明显不均时才拿软阈值线补：行高超过中位数 1.5 倍，且软线落在带内、
    # 够长、离上下沿不太近。
    if soft_horizontal:
        ys, soft_h = _add_soft_rows(ys, soft_horizontal, left, right, height)
        # 补出来的行线必须同时进 h_lines，否则并查集认为上下两行之间没有分隔线，
        # 又把刚切开的格子并回一个合并格。
        kept_h = [*kept_h, *soft_h]
    if image is not None:
        kept_h = _complete_row_segments(image, threshold, xs, ys, kept_h)
    rows = len(ys) - 1
    min_rows = MIN_ROWS if columns >= MIN_COLUMNS else 2
    if rows < min_rows or rows * columns > MAX_CELLS:
        return None
    # 段的几何门槛：报告类页面里零散的分隔线也能凑出一段，但它们又矮又窄、
    # 横线长短不齐。真表单（病历 11 列 × 3 行）段高占页 8% 以上、横线几乎满宽。
    if bottom - top < height * 0.08 or right - left < width * 0.4:
        return None
    full_rows = sum(1 for item in kept_h if item[2] - item[1] >= (right - left) * 0.7)
    if full_rows + 2 < rows:
        return None
    kept_v = [item for item in vertical if item[0] in raw]
    # 补出来的列线也要进 v_lines，否则 _cell_groups 认为这几格之间没有分隔线，
    # 会把它们并成一个合并单元格（GLU / HbA1C / UA 三格又被合成一格）。
    kept_v += [(x, top, bottom) for x in xs if x not in raw]
    return TableGrid(
        xs=xs,
        ys=ys,
        left=left,
        right=right,
        top=ys[0],
        bottom=ys[-1],
        h_lines=tuple(kept_h),
        v_lines=tuple(kept_v),
    )


def detect_grids(
    image: Image.Image, threshold: int = INK_THRESHOLD, cells: list[CellText] | None = None
) -> list[TableGrid]:
    """一页多表：按竖线纵向分段，逐段建网格。单表页通常只回来一个。"""
    horizontal, vertical, width, height = _scan_lines(image, threshold)
    if len(horizontal) < 2 or len(vertical) < 2:
        return []
    grids: list[TableGrid] = []
    soft: list[tuple[float, int, int]] = []
    if cells:
        try:
            soft = _scan_lines(image, SOFT_INK_THRESHOLD, horizontal_only=True)[0]
        except Exception:  # 软扫描失败就不补行线
            soft = []
    for top, bottom, xs in _segments(vertical, height):
        grid = _grid_from_segment(
            top,
            bottom,
            xs,
            vertical,
            horizontal,
            width,
            height,
            cells,
            soft,
            image=image,
            threshold=threshold,
        )
        if grid is not None:
            grids.append(grid)
    return grids


def detect_grid(image: Image.Image, threshold: int = INK_THRESHOLD) -> TableGrid | None:
    """检出页面主表格的网格；没有框线表格时返回 None。

    行边界不能只取「接近全宽」的横线：真实表格里跨行合并区的行线只覆盖部分列。
    云计算白皮书 p59（18 行 4 列、一级指标跨 5–9 行）全宽横线只有 9 条，按全宽筛
    只剩 8 行、四列被压成两列，cell CER 一路飙到 83.95%。所以改成：竖线定列与纵向
    范围，再收该范围内所有「长过半格」的横线做行边界；合并仍由 :func:`_cell_groups`
    按每条线的实际跨度判断。
    """
    horizontal, vertical, width, height = _scan_lines(image, threshold)
    if len(horizontal) < 2 or len(vertical) < 2:
        return None

    horizontal = _group_parallel(horizontal)
    vertical = _group_parallel(vertical)

    # 竖线是最稳的锚：表框和列分隔线都是竖的，文字竖笔短得多。
    tall = [item for item in vertical if item[2] - item[1] >= height * MIN_V_RUN_RATIO * 0.5]
    if len(tall) >= MIN_COLUMNS + 1:
        xs = _dedupe([item[0] for item in tall], max(width * 0.008, 2.0))
        if len(xs) >= MIN_COLUMNS + 1:
            top = min(item[1] for item in tall)
            bottom = max(item[2] for item in tall)
            left, right = xs[0], xs[-1]
            if bottom - top >= height * 0.05 and right - left >= width * 0.1:
                cell_width = (right - left) / max(len(xs) - 1, 1)
                kept_h = [
                    item
                    for item in horizontal
                    if top - height * 0.01 <= item[0] <= bottom + height * 0.01
                    and item[2] - item[1] >= cell_width * 0.4
                ]
                ys = _dedupe([item[0] for item in kept_h], max(height * 0.006, 2.0))
                kept_h = _complete_row_segments(image, threshold, xs, ys, kept_h)
                # 两行的小表也要认：云计算白皮书 p60 就是 2 行 4 列的指标说明表，
                # 按 MIN_ROWS+1 条横线筛会整张丢掉，退给结构模型后一格吃掉两列。
                if len(ys) >= MIN_ROWS:
                    guarded = _guarded_grid(xs, ys, kept_h, tall, width, height, left, right)
                    if guarded is not None:
                        return guarded

    return _wide_line_grid(horizontal, vertical, width, height)


def _guarded_grid(
    xs: list[float],
    ys: list[float],
    kept_h: list[tuple[float, int, int]],
    tall: list[tuple[float, int, int]],
    width: int,
    height: int,
    left: float,
    right: float,
) -> TableGrid | None:
    """竖线锚定方案的收尾：按 ys 收紧上下边界、剔掉越界竖线，再做规模门槛。"""
    top, bottom = ys[0], ys[-1]
    kept_v = [item for item in tall if left - width * 0.02 <= item[0] <= right + width * 0.02]
    rows, columns = len(ys) - 1, len(xs) - 1
    if not (MIN_COLUMNS <= columns <= MAX_COLUMNS and rows >= 2):
        return None
    if rows * columns > MAX_CELLS:
        return None
    return TableGrid(
        xs=xs,
        ys=ys,
        left=left,
        right=right,
        top=top,
        bottom=bottom,
        h_lines=tuple(kept_h),
        v_lines=tuple(kept_v),
    )


def _wide_line_grid(
    horizontal: list[tuple[float, int, int]],
    vertical: list[tuple[float, int, int]],
    width: int,
    height: int,
) -> TableGrid | None:
    """旧策略：用最长横线定表宽、只留接近全宽的横线。竖线不成网格时兜底。"""
    # 最长横线决定表格左右边界；只保留与它重叠够多的横线。
    anchor = max(horizontal, key=lambda item: item[2] - item[1])
    left, right = anchor[1], anchor[2]
    span = max(right - left, 1)
    kept_h = [
        item
        for item in horizontal
        if item[1] <= left + span * 0.3 and item[2] >= right - span * 0.3
    ]
    if len(kept_h) < 2:
        kept_h = horizontal
    top = min(item[0] for item in kept_h)
    bottom = max(item[0] for item in kept_h)
    if bottom - top < height * 0.05:
        return None

    kept_v = [
        item
        for item in vertical
        if left - width * 0.02 <= item[0] <= right + width * 0.02
        and item[1] <= bottom - (bottom - top) * 0.2
        and item[2] >= top + (bottom - top) * 0.2
    ]
    if len(kept_v) < 2:
        return None

    xs = _dedupe([item[0] for item in kept_v], max(width * 0.008, 2.0))
    ys = _dedupe([item[0] for item in kept_h], max(height * 0.006, 2.0))
    rows, columns = len(ys) - 1, len(xs) - 1
    if not (MIN_COLUMNS <= columns <= MAX_COLUMNS and rows >= 2):
        return None
    if rows * columns > MAX_CELLS:
        return None

    return TableGrid(
        xs=xs,
        ys=ys,
        left=left,
        right=right,
        top=top,
        bottom=bottom,
        h_lines=tuple(kept_h),
        v_lines=tuple(kept_v),
    )


def _dedupe(values: list[float], tolerance: float) -> list[float]:
    kept: list[float] = []
    for value in sorted(values):
        if not kept or value - kept[-1] > tolerance:
            kept.append(value)
    return kept


def _fill_gaps(xs: list[float], ratio: float = FILL_GAP_RATIO) -> list[float]:
    """列边界里被文字压断的线，按「中位列宽」均分补回来。

    表头每列只有两三个字时（ALT / UA / GLU 这类），字几乎顶满列宽，竖线被压出
    几像素断口就过不了长度门槛。实测病历表单 11 列只检出 9 条，1018→1302 这段
    本该是三列（真值 1118 / 1224），少两条列线会让三个表头并进一格。
    只在间距超过中位列宽 ``ratio`` 倍时才补，正常宽列不受影响。
    """
    if len(xs) < 3:
        return xs
    gaps = [xs[index + 1] - xs[index] for index in range(len(xs) - 1)]
    median = sorted(gaps)[len(gaps) // 2]
    if median <= 0:
        return xs
    filled = [xs[0]]
    for left, right in zip(xs, xs[1:], strict=False):
        steps = max(1, round((right - left) / median)) if right - left > median * ratio else 1
        for step in range(1, steps):
            filled.append(left + (right - left) * step / steps)
        filled.append(right)
    return filled


def _index_of(bounds: list[float], value: float) -> int:
    """value 落在第几个区间（0 起），越界时夹到首尾。"""
    for index in range(len(bounds) - 1):
        if value < bounds[index + 1]:
            return index
    return len(bounds) - 2


def _distance(first: str, second: str) -> int:
    """编辑距离（跨列块切分的采信判据用）。"""
    if first == second:
        return 0
    if not first or not second:
        return len(first) or len(second)
    previous = list(range(len(second) + 1))
    for row_index, first_char in enumerate(first, start=1):
        current = [row_index] + [0] * len(second)
        for column_index, second_char in enumerate(second, start=1):
            current[column_index] = min(
                previous[column_index] + 1,
                current[column_index - 1] + 1,
                previous[column_index - 1] + (0 if first_char == second_char else 1),
            )
        previous = current
    return previous[-1]


def _consume_prefix(text: str, prefix: str, budget: int) -> str | None:
    """把 ``text`` 按 ``prefix`` 切掉前面一段，返回剩下的原文；不像前缀时返回 None。

    比「逐段重认再拼回去」稳得多：右列重认常把换行顺序读反（`Snowflake…PolarDB、S`），
    一拼就过不了闸门。这里只信左段重认的**长度**，右段直接沿用整块 OCR 的原文。
    """
    key = "".join(prefix.split())
    if not key:
        return None
    marked = [(index, char) for index, char in enumerate(text) if not char.isspace()]
    target = "".join(char for _, char in marked)
    # 从「最接近左段字数」的切点往外试：从大到小试会把右段开头的字（`Pol`）一起吃掉。
    candidates = sorted(
        range(max(1, len(key) - budget), min(len(target), len(key) + budget) + 1),
        key=lambda size: abs(size - len(key)),
    )
    for size in candidates:
        if size >= len(marked):
            continue
        if _distance(target[:size], key) <= budget:
            return text[marked[size][0] :].strip()
    return None


def _split_by_advance(grid: TableGrid, cell: CellText, first: int, last: int) -> list[str] | None:
    """按「平均字宽」把跨列块切成若干段，返回每段文字；不靠谱时返回 None。

    病历表单的 `开始服用时间停止服用时间备注` 跨 3 列，逐列重认在 190 px 宽、36 px 高的
    格子里只读得出 `服用时门` 这种残字，前缀匹配必然失败，整块只能留在第一列，另外两列
    空着——3 个表头一起错。但中文印刷体是等宽的：块宽 454 px、14 字 → 32.4 px/字，用网格
    竖线位置反推切点（1149 → 第 6 字、1343 → 第 12 字），正好是 6/6/2。

    为了不误切真合并单元格与跨列长句，限制得很死：纯汉字、每段至少 2 字、块左右边缘要贴住
    首末列边界（误差不超过 1.5 字宽）、字宽落在 6–90 px。真合并单元格即使被切开，落在同一个
    并查集根上仍会被 :func:`matrix_from_grid` 拼回一格。
    """
    columns = last - first + 1
    target = "".join(cell.text.split())
    if columns < 2 or len(target) < columns * 2:
        return None
    if any(not ("\u4e00" <= char <= "\u9fff") for char in target):
        return None
    left, top, right, bottom = cell.bbox
    advance = (right - left) / len(target)
    if not 6.0 <= advance <= 90.0:
        return None
    if abs(left - grid.xs[first]) > advance * 1.5 or abs(right - grid.xs[last + 1]) > advance * 1.5:
        return None
    cuts = [int(round((grid.xs[column + 1] - left) / advance)) for column in range(first, last)]
    if cuts[0] < 2 or cuts[-1] > len(target) - 2:
        return None
    if any(cuts[index] >= cuts[index + 1] for index in range(len(cuts) - 1)):
        return None
    bounds = [0, *cuts, len(target)]
    pieces = [target[bounds[index] : bounds[index + 1]] for index in range(columns)]
    if any(len(piece) < 2 for piece in pieces):
        return None
    return pieces


def _split_spanning_cells(grid: TableGrid, cells: list[CellText], reader) -> list[CellText]:
    """把「一块文字横跨两列」的文本块按网格竖线切开，逐列重认。

    Windows OCR 会把并排两列的两段文字并成一行（云计算白皮书 p60 的
    「数据服务云化部署比例 | PolarDB、Snowflake 等…」），一块文字压住两列，
    按中心点落格只能整块塞进左边那格，右边那格空着，两格一起错。

    只在**切完能拼回原文**时才采信（切出的各段去掉空白拼起来，与原串的编辑距离
    ≤ max(2, 10%)）：真正的跨列合并单元格切开后拼不回原串，保持整块——何况
    即使切开，落在同一个并查集根上时 :func:`matrix_from_grid` 仍会拼回一格。
    """
    if reader is None or not cells:
        return cells
    output: list[CellText] = []
    for cell in cells:
        if not cell.text.strip():
            output.append(cell)
            continue
        left, top, right, bottom = cell.bbox
        first = _index_of(grid.xs, left + 1.0)
        last = _index_of(grid.xs, max(right - 1.0, left + 1.0))
        if last <= first or last >= grid.columns:
            output.append(cell)
            continue
        # 真合并单元格（整行说明、跨列签名栏）中间没有竖线，不能按列硬切；
        # 只有这位文本确实横跨各列之间都有分隔线时，才可能是 OCR 把多格并成一块。
        tolerance = max((grid.right - grid.left) * 0.01, 4.0)
        if not all(
            _separated(grid.v_lines, grid.xs[column + 1], top, bottom, tolerance)
            for column in range(first, last)
        ):
            output.append(cell)
            continue
        # OCR 偶尔会把中间那条竖线也读出来（斜 0.7° 的病历 p9 表头读成
        # `药品名称|商品名`）。这是最硬的信号：段数正好等于跨过的列数就直接切，
        # 不用再逐列重认（窄格重认认不准，`服用时门` 这种错字会让前缀匹配失败）。
        separators = [normalize_text(piece) for piece in cell.text.replace("｜", "|").split("|")]
        separators = [piece for piece in separators if piece]
        if len(separators) >= 2 and len(separators) == last - first + 1:
            output.extend(
                CellText(
                    text,
                    (
                        max(left, grid.xs[first + offset]),
                        top,
                        min(right, grid.xs[first + offset + 1]),
                        bottom,
                    ),
                )
                for offset, text in enumerate(separators)
            )
            continue
        # 中文印刷体等宽，逐列重认又认不准时（`服用时门`）按平均字宽反推切点。
        by_advance = _split_by_advance(grid, cell, first, last)
        if by_advance is not None:
            output.extend(
                CellText(
                    text,
                    (
                        max(left, grid.xs[first + offset]),
                        top,
                        min(right, grid.xs[first + offset + 1]),
                        bottom,
                    ),
                )
                for offset, text in enumerate(by_advance)
            )
            continue
        pieces: list[CellText] = []
        remaining = cell.text
        budget = max(1, int(len("".join(cell.text.split())) * 0.1))
        ok = True
        for column in range(first, last):
            x0 = max(left, grid.xs[column] + 2.0)
            x1 = min(right, grid.xs[column + 1] - 2.0)
            if x1 - x0 < 8.0 or bottom - top < 8.0:
                ok = False
                break
            head = normalize_text(reader((x0, top + 1.0, x1, bottom - 1.0)))
            tail = _consume_prefix(remaining, head, budget)
            if tail is None:
                ok = False
                break
            pieces.append(CellText(head, (x0, top, x1, bottom)))
            remaining = tail
        if not ok or not remaining:
            output.append(cell)
            continue
        x0 = max(left, grid.xs[last] + 2.0)
        pieces.append(CellText(remaining, (x0, top, min(right, grid.xs[last + 1] - 2.0), bottom)))
        output.extend(pieces)
    return output


def _separated(
    lines: tuple[tuple[float, int, int], ...],
    position: float,
    start: float,
    end: float,
    tolerance: float,
) -> bool:
    """边界位置上有线，且线跨过 start–end 这一段的过半宽度。"""
    span = max(end - start, 1.0)
    for line_position, line_start, line_end in lines:
        if abs(line_position - position) > tolerance:
            continue
        overlap = min(line_end, end) - max(line_start, start)
        if overlap >= span * 0.5:
            return True
    return False


def _cell_groups(grid: TableGrid) -> list[int]:
    """并查集：没有分隔线的相邻格子属于同一个（合并）单元格；返回每格的代表元。"""
    columns = grid.columns
    total = grid.rows * columns
    parent = list(range(total))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(first: int, second: int) -> None:
        first_root, second_root = find(first), find(second)
        if first_root != second_root:
            parent[second_root] = first_root

    tolerance = max((grid.right - grid.left) * 0.01, 4.0)
    for row in range(grid.rows):
        for column in range(columns):
            index = row * columns + column
            if column + 1 < columns and not _separated(
                grid.v_lines, grid.xs[column + 1], grid.ys[row], grid.ys[row + 1], tolerance
            ):
                union(index, index + 1)
            if row + 1 < grid.rows and not _separated(
                grid.h_lines, grid.ys[row + 1], grid.xs[column], grid.xs[column + 1], tolerance
            ):
                union(index, index + columns)
    return [find(index) for index in range(total)]


def _fill_blanks(
    grid: TableGrid,
    roots: list[int],
    matrix: list[list[str]],
    reader,
    anchors: dict[int, tuple[int, int]] | None = None,
) -> set[tuple[int, int]]:
    """对矩阵里的空格按格重认一次（只填、不覆盖），最多 ``MAX_BLANK_FILL`` 格。

    只有并查集里的「根」格才重认：合并区里其余格位的文字本应落在根所对应的
    锚点格上（``anchors[root]`` 不一定是根下标本身，如根取右下格而文本落在左上格）。
    返回被填过的格坐标，便于后续做「跨行块截断」。
    """
    filled: set[tuple[int, int]] = set()
    if not reader:
        return filled
    try:
        boxes = _merged_boxes(grid)
    except Exception:  # 拿不到格框就跳过补空
        return filled
    columns = grid.columns
    first_positions: dict[int, tuple[int, int]] = {}
    if anchors is not None:
        for index, root in enumerate(roots):
            if root not in first_positions:
                first_positions[root] = divmod(index, columns)
    count = 0
    for index, root in enumerate(roots):
        if count >= MAX_BLANK_FILL:
            return filled
        row, column = divmod(index, columns)
        if anchors is not None:
            # 有字的合并区只认 OCR 落字锚点；完全空的格子（含合并区）只认
            # 该根的首个格位，既避免覆盖格重复识别，也不漏掉 OCR 漏认的空格。
            if anchors.get(root, first_positions[root]) != (row, column):
                continue
        elif root != index:
            continue
        if matrix[row][column]:
            continue
        bbox = boxes.get(root)
        if not bbox:
            continue
        count += 1
        try:
            text = reader(bbox)
        except Exception:  # 单格失败就当空格
            continue
        if text:
            matrix[row][column] = text
            filled.add((row, column))
    return filled


def _trim_duplicate_tails(matrix: list[list[str]], filled: set[tuple[int, int]]) -> None:
    """跨行 OCR 块的尾巴在补空格里又出现时，从上方格删掉这段重复。

    Windows OCR 会把「药师建议：」「药师签名：」两行连成一块，整块落在上一格；
    下方格补空后单独认出了「药师签名：」。此时上方格的尾串正好是下方格全文，
    去掉这段才能让两格各归其位。只在「上方严格更长且以下方全文结尾」时截断，
    两格内容相同（如两行都写「备注」）不会触发。
    """
    for row, column in sorted(filled):
        below = matrix[row][column].strip()
        if not below or row == 0:
            continue
        above = matrix[row - 1][column]
        text = above.strip()
        if len(text) > len(below) and text.endswith(below):
            matrix[row - 1][column] = text[: len(text) - len(below)].strip()


def _order_cell_items(items: list[CellText]) -> list[CellText]:
    """同一合并区内的多个文本块：先按行聚类，行内再按 x 从左到右。

    横向合并区里各列数字的 y 有 1–4px 基线抖动，直接按 (y, x) 排序会把
    「0 5 20 11 1」排成「20 5 11 0 1」。按行高的一半聚类后同行内按 x 排序。
    """
    if len(items) <= 1:
        return items
    heights = sorted(max(item.bbox[3] - item.bbox[1], 1.0) for item in items)
    tolerance = max(4.0, heights[len(heights) // 2] * 0.5)
    ordered = sorted(items, key=lambda item: ((item.bbox[1] + item.bbox[3]) / 2, item.bbox[0]))
    lines: list[list] = []
    for item in ordered:
        center = (item.bbox[1] + item.bbox[3]) / 2
        if lines and abs(center - lines[-1][0]) <= tolerance:
            lines[-1][1].append(item)
            lines[-1][0] = sum((row.bbox[1] + row.bbox[3]) / 2 for row in lines[-1][1]) / len(
                lines[-1][1]
            )
        else:
            lines.append([center, [item]])
    result: list[CellText] = []
    for _, row_items in lines:
        result.extend(sorted(row_items, key=lambda item: item.bbox[0]))
    return result


def _repair_reversed_ranges(
    grid: TableGrid,
    roots: list[int],
    matrix: list[list[str]],
    reader,
) -> None:
    """倒挂的数字区间（如 ``69-09``）说明整页 OCR 把区间读错了，按格重认一次。

    整页 OCR 在密集表头里会把 ``60-69`` 读成 ``69-09``（置信度仍接近 1），
    裁剪单格重认能读对；只在「起点 > 终点」这种不可能合法的区间上触发，
    不影响正常单元格，也不会给每格都加一次 OCR。
    """
    if reader is None:
        return
    columns = grid.columns
    boxes: dict[int, tuple[float, float, float, float]] | None = None
    for row_index in range(grid.rows):
        for column_index in range(columns):
            text = "".join(matrix[row_index][column_index].split())
            match = _RANGE_PATTERN.match(text)
            if not match or int(match.group(1)) <= int(match.group(2)):
                continue
            if boxes is None:
                boxes = _merged_boxes(grid)
            bbox = boxes.get(roots[row_index * columns + column_index])
            if not bbox:
                continue
            try:
                reread = normalize_text(reader(bbox))
            except Exception:  # 单格重认失败就保留原文
                continue
            if not reread:
                continue
            reread_match = _RANGE_PATTERN.match("".join(reread.split()))
            if reread_match and int(reread_match.group(1)) > int(reread_match.group(2)):
                continue
            matrix[row_index][column_index] = reread


def _matrix_and_merges_from_grid(
    grid: TableGrid,
    cells: list[CellText],
    blank_reader=None,
    roman_reader=None,
) -> _TableBuild:
    """按网格落格，返回归约矩阵/合并区，以及带列宽行高的版面矩阵。"""
    if grid.rows < 2:
        return _TableBuild()
    # 2 列也要放行：签章区就是「药师签名 | 日期」这种两列小表，MIN_COLUMNS=3 会把它整张拒掉。
    if not 2 <= grid.columns <= MAX_COLUMNS:
        return _TableBuild()
    roots = _cell_groups(grid)
    columns = grid.columns
    slots: dict[int, list[CellText]] = {}
    anchors: dict[int, tuple[int, int]] = {}
    for cell in cells:
        if not cell.text.strip():
            continue
        center_x = (cell.bbox[0] + cell.bbox[2]) / 2
        center_y = (cell.bbox[1] + cell.bbox[3]) / 2
        if not (grid.left <= center_x <= grid.right and grid.top <= center_y <= grid.bottom):
            continue
        row_index = _index_of(grid.ys, center_y)
        column_index = _index_of(grid.xs, center_x)
        root = roots[row_index * columns + column_index]
        slots.setdefault(root, []).append(cell)
        position = (row_index, column_index)
        if root not in anchors or position < anchors[root]:
            anchors[root] = position

    matrix = [["" for _ in range(columns)] for _ in range(grid.rows)]
    for root_key, cell_items in slots.items():
        cell_items = _order_cell_items(cell_items)
        text = " ".join(normalize_text(item.text) for item in cell_items).strip()
        anchor_row, anchor_column = anchors[root_key]
        matrix[anchor_row][anchor_column] = text

    if blank_reader is not None:
        filled = _fill_blanks(grid, roots, matrix, blank_reader, anchors)
        if filled:
            _trim_duplicate_tails(matrix, filled)
    _fill_roman_blanks(grid, roots, matrix, roman_reader)
    _repair_reversed_ranges(grid, roots, matrix, blank_reader)

    # 整行/整列都空时去掉（页眉装饰线、表格外的边框线常带出空行）；但内部空行
    # 过多说明横线把行切错了（摆正后的扫描件常见：2×N 条线里夹着假线，内容被挤到
    # 一半的行上），这种网格不如不要。
    empty_rows = sum(1 for line in matrix if not any(value for value in line))
    if empty_rows > max(1, int(len(matrix) * 0.3)) and not _rows_uniform(grid.ys):
        return _TableBuild()
    # 空行一律删掉：单元格级 CER 与顺序无关，删空行不会错位；留着反而让「矩阵已铺满
    # 网格」的判据失真，把该走逐格重认的页（病历 p9）挡在 refine 外面（0% → 14.02%）。
    kept_rows = [index for index, line in enumerate(matrix) if any(value for value in line)]
    filtered = [matrix[index] for index in kept_rows]
    # 空白表单常常只有表头一行有字、数据行全空，压缩后只剩 1 行——那不是假表，
    # 签章区甚至只有 1 行 2 列（「药师签名 | 日期」）。只有 1 行 1 列才算凑出来的假网格。
    if not filtered or (len(filtered) < 2 and len(filtered[0]) < 2):
        return _TableBuild()
    kept_columns = [
        index for index in range(len(filtered[0])) if any(line[index] for line in filtered)
    ]
    if len(kept_columns) < 2:
        return _TableBuild()
    # 合并区坐标映射到删空行/空列后的矩阵；只保留矩形区域，避免 Word 合并出怪形。
    row_map = {old: new for new, old in enumerate(kept_rows)}
    groups: dict[int, list[tuple[int, int]]] = {}
    for row_index in range(grid.rows):
        for column_index in range(columns):
            root = roots[row_index * columns + column_index]
            groups.setdefault(root, []).append((row_index, column_index))

    def mapped_merges(column_map: dict[int, int]) -> tuple[tuple[int, int, int, int], ...]:
        merges: list[tuple[int, int, int, int]] = []
        for positions in groups.values():
            if len(positions) < 2:
                continue
            r0 = min(row for row, _ in positions)
            r1 = max(row for row, _ in positions)
            c0 = min(column for _, column in positions)
            c1 = max(column for _, column in positions)
            if (r1 - r0 + 1) * (c1 - c0 + 1) != len(positions):
                continue
            mapped_rows = [row_map[row] for row in range(r0, r1 + 1) if row in row_map]
            mapped_columns = [
                column_map[column] for column in range(c0, c1 + 1) if column in column_map
            ]
            if not mapped_rows or not mapped_columns:
                continue
            nr0, nr1 = min(mapped_rows), max(mapped_rows)
            nc0, nc1 = min(mapped_columns), max(mapped_columns)
            if nr1 > nr0 or nc1 > nc0:
                merges.append((nr0, nc0, nr1, nc1))
        return tuple(sorted(merges))

    column_map = {old: new for new, old in enumerate(kept_columns)}
    result = [[line[index] for index in kept_columns] for line in filtered]
    reduced_merges = mapped_merges(column_map)

    # 版面矩阵：被有字合并区吸收的空列（交错列线留下的窄列）也保留并带上真实宽度，
    # 否则 Word 网格里丢掉这段宽度，「分数段/人数/百分比」「60分以下」等列会按别的
    # 列宽缩水（A3 试卷表 70-79 / 60分以下 少 51 / 53 px）；从未被任何有字合并区覆盖的
    # 全空列仍按装饰线剔除。
    occupied = {
        roots[row_index * columns + column_index]
        for row_index in kept_rows
        for column_index in range(columns)
        if matrix[row_index][column_index]
    }
    layout_columns = [
        column
        for column in range(columns)
        if column in column_map
        or any(roots[row * columns + column] in occupied for row in kept_rows)
    ]
    layout_map = {old: new for new, old in enumerate(layout_columns)}
    layout = TableLayout(
        matrix=[[line[index] for index in layout_columns] for line in filtered],
        merges=mapped_merges(layout_map),
        column_widths=tuple(grid.xs[index + 1] - grid.xs[index] for index in layout_columns),
        row_heights=tuple(grid.ys[index + 1] - grid.ys[index] for index in kept_rows),
    )
    return _TableBuild(result, reduced_merges, layout)


def matrix_from_grid(
    grid: TableGrid,
    cells: list[CellText],
    blank_reader=None,
    roman_reader=None,
) -> list[list[str]]:
    """按网格把文本块落到单元格里；同格多行拼接，合并单元格并成一格。

    ``blank_reader`` 用来补空格：逐格 OCR 偶尔会漏掉孤立的小字（200 dpi 下 Windows OCR
    会直接把单个字符判成非文本，`7` 整格消失）。给了它就对这些空格按格重认一次，
    只填空格、不动已有内容——补空必须在去掉空行/空列**之前**做，否则格位已经对不上。
    """
    return _matrix_and_merges_from_grid(grid, cells, blank_reader, roman_reader).matrix


def _rotate_point(
    x: float, y: float, angle: float, center: tuple[float, float]
) -> tuple[float, float]:
    """按 PIL 的逆时针约定旋转一个点（角度为度）。"""
    radians = math.radians(angle)
    cos, sin = math.cos(radians), math.sin(radians)
    dx, dy = x - center[0], y - center[1]
    return center[0] + dx * cos + dy * sin, center[1] - dx * sin + dy * cos


def rotate_cells(
    cells: list[CellText], angle: float, center: tuple[float, float]
) -> list[CellText]:
    """把文本块坐标旋转到同一角度（用于先去倾斜再落格）。"""
    rotated: list[CellText] = []
    for cell in cells:
        x0, y0, x1, y1 = cell.bbox
        corners = [
            _rotate_point(x, y, angle, center) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))
        ]
        xs = [point[0] for point in corners]
        ys = [point[1] for point in corners]
        rotated.append(CellText(cell.text, (min(xs), min(ys), max(xs), max(ys))))
    return rotated


def estimate_skew(image: Image.Image, work_size: int = 800) -> float:
    """估计页面倾斜角度（度，PIL 逆时针为正的「纠正角」）；正立页面返回 0。"""
    gray = image.convert("L")
    scale = min(1.0, work_size / max(gray.width, gray.height, 1))
    if scale < 1:
        gray = gray.resize(
            (max(int(gray.width * scale), 1), max(int(gray.height * scale), 1)),
            Image.Resampling.BILINEAR,
        )
    lines: list[float] = []
    best_angle, best_score = 0.0, -1.0
    for step in range(-6, 7):
        angle = step * 0.5
        rotated = gray.rotate(angle, resample=Image.Resampling.BILINEAR, fillcolor=255)
        profile = rotated.resize((1, rotated.height), Image.Resampling.BOX)
        values = [255 - value for value in profile.tobytes()]
        mean = sum(values) / max(len(values), 1)
        score = sum((value - mean) ** 2 for value in values) / max(len(values), 1)
        if score > best_score:
            best_angle, best_score = angle, score
        lines.append(score)
    if best_score <= 0:
        return 0.0
    middle = lines[6]  # step == 0 的分数
    return best_angle if best_score > middle * 1.02 else 0.0


def _straighten(image: Image.Image) -> tuple[Image.Image, float, tuple[float, float]]:
    """按估计角度摆正页面；返回 (图, 角度, 旋转中心)。"""
    angle = estimate_skew(image)
    if abs(angle) < MIN_SKEW:
        return image, 0.0, (image.width / 2, image.height / 2)
    center = (image.width / 2, image.height / 2)
    straightened = image.rotate(
        angle, resample=Image.Resampling.BICUBIC, center=center, fillcolor=(255, 255, 255)
    )
    return straightened, angle, center


def _merged_boxes(grid: TableGrid) -> dict[int, tuple[float, float, float, float]]:
    """每个（合并）单元格的包围盒：key 是并查集代表元。"""
    roots = _cell_groups(grid)
    columns = grid.columns
    boxes: dict[int, list[float]] = {}
    for row in range(grid.rows):
        for column in range(columns):
            root = roots[row * columns + column]
            x0, y0 = grid.xs[column], grid.ys[row]
            x1, y1 = grid.xs[column + 1], grid.ys[row + 1]
            if root not in boxes:
                boxes[root] = [x0, y0, x1, y1]
                continue
            target = boxes[root]
            target[0] = min(target[0], x0)
            target[1] = min(target[1], y0)
            target[2] = max(target[2], x1)
            target[3] = max(target[3], y1)
    return {key: (value[0], value[1], value[2], value[3]) for key, value in boxes.items()}


def _occupied_roots(
    grid: TableGrid, cells: list[CellText]
) -> tuple[set[int], dict[int, tuple[int, int]]]:
    """哪些（合并）格上压着文字，以及每格的代表位置。"""
    roots = _cell_groups(grid)
    columns = grid.columns
    anchors: dict[int, tuple[int, int]] = {}
    for row in range(grid.rows):
        for column in range(columns):
            root = roots[row * columns + column]
            if root not in anchors:
                anchors[root] = (row, column)
    occupied: set[int] = set()
    for cell in cells:
        if not cell.text.strip():
            continue
        left = max(cell.bbox[0], grid.left)
        right = min(cell.bbox[2], grid.right)
        top = max(cell.bbox[1], grid.top)
        bottom = min(cell.bbox[3], grid.bottom)
        if right <= left or bottom <= top:
            continue
        # 用「相交」而不是「中心落入」：被 OCR 连成一块的跨列文字，中心只落在其中
        # 一格，旁边被连走的格（「商品名」「备注」）就永远拿不到重认机会。
        row_from = _index_of(grid.ys, top)
        row_to = _index_of(grid.ys, max(bottom - 1, top))
        column_from = _index_of(grid.xs, left)
        column_to = _index_of(grid.xs, max(right - 1, left))
        for row in range(row_from, row_to + 1):
            for column in range(column_from, column_to + 1):
                occupied.add(roots[row * columns + column])
    return occupied, anchors


def refine_matrix(
    image: Image.Image,
    grid: TableGrid,
    cells: list[CellText],
    ocr,
    rerender=None,
) -> list[list[str]]:
    """按网格逐格裁图、拼成一条长图重认，再落回格子。

    Windows OCR 按「行」聚合，表头相邻两格只隔十几像素就连成一块
    （病历表单「开始服用时间停止服用时间备注」被认成一格、「HbA1C UA GLU」被认成
    一格），几何再准也分不开。一格一图裁出来、横向拼开留足白，实测 11 个表头
    认回 11 个块、8 个表头认回 8 个块，字全对。

    传入 ``rerender`` 时每格从 PDF 矢量层按高 dpi 重出图，而不是在整页位图上裁：
    图像页（扫描件）重渲只是放大已有像素，矢量页则能绕开 JPEG 压缩与旋转插值，
    8 pt 小字直接回到清晰状态。
    """
    occupied, anchors = _occupied_roots(grid, cells)
    if not occupied:
        return []
    boxes = _merged_boxes(grid)

    crops: list[tuple[int, Image.Image]] = []
    for root in sorted(occupied, key=lambda key: anchors[key]):
        x0, y0, x1, y1 = boxes[root]
        crop = None
        if rerender is not None:
            try:
                data = rerender((x0, y0, x1, y1))
            except Exception:  # 重渲失败就退回位图裁剪
                data = None
            if data:
                crop = Image.open(io.BytesIO(data)).convert("RGB")
        if crop is None:
            padding = max(1, int((y1 - y0) * 0.06))
            left, top = int(x0) + 3, int(y0) + padding
            right, bottom = int(x1) - 3, int(y1) - padding
            if right - left < 6 or bottom - top < 6:
                continue
            crop = image.crop((left, top, right, bottom))
        if crop.width < 6 or crop.height < 6:
            continue
        crops.append((root, crop))
    if not crops:
        return []
    if len(crops) > MAX_STRIP_CELLS:
        return []

    gap = max(40, int(max(crop.height for _, crop in crops) * STRIP_GAP_RATIO))
    height = max(crop.height for _, crop in crops) + 16
    width = sum(crop.width for _, crop in crops) + gap * (len(crops) + 1)
    if width > MAX_REFINE_STRIP_WIDTH:
        return []
    strip = Image.new("RGB", (width, height), "white")
    spans: list[tuple[int, int, int]] = []
    cursor = gap
    for root, crop in crops:
        strip.paste(crop, (cursor, (height - crop.height) // 2))
        spans.append((cursor, cursor + crop.width, root))
        cursor += crop.width + gap

    buffer = io.BytesIO()
    strip.save(buffer, format="PNG")
    try:
        boxes_in_strip = ocr.recognize_image_boxes(buffer.getvalue())
    except Exception:  # 重认失败就退回原矩阵
        return []

    texts: dict[int, list[str]] = {}
    for box in boxes_in_strip:
        if not box.text.strip() or box.bbox is None:
            continue
        centre = (box.bbox[0] + box.bbox[2]) / 2
        for left, right, root in spans:
            if left <= centre <= right:
                texts.setdefault(root, []).append(box.text)
                break

    # 拼图里没认到字的格子单独再认一遍：窄格（「备注」「商品名」只有两个字宽）
    # 仍可能被相邻格连走，整条拼图重做不如按格补。
    retried = 0
    for root, crop in crops:
        if root in texts or retried >= MAX_CELL_RETRY:
            continue
        retried += 1
        buffer = io.BytesIO()
        crop.save(buffer, format="PNG")
        try:
            boxes_one = ocr.recognize_image_boxes(buffer.getvalue())
        except Exception:  # 单格失败就当空格
            continue
        words = [box.text for box in boxes_one if box.text.strip()]
        if words:
            texts[root] = words

    columns = grid.columns
    matrix = [["" for _ in range(columns)] for _ in range(grid.rows)]
    for root, items in texts.items():
        row, column = anchors[root]
        matrix[row][column] = " ".join(normalize_text(item) for item in items).strip()
    if not any(any(value for value in line) for line in matrix):
        return []
    keep_columns = [index for index in range(columns) if any(line[index] for line in matrix)]
    if len(keep_columns) < 2:
        return []
    matrix = [line for line in matrix if any(value for value in line)]
    return [[line[index] for index in keep_columns] for line in matrix]


def _blank_reader(ocr, rerender, image: Image.Image | None = None):
    """给「空格补认」用的读字器：一格一图重渲后单独 OCR。

    放大后的孤立单字（`7`）会被 Windows OCR 判成非文本，所以重渲认不到时再从原图
    裁格、缩到 0.7 倍再认一次——多尺度是唯一能同时照顾小字与孤立字符的办法。
    没有 ``rerender``（倾斜图走不了矢量重渲）时只剩位图裁格这一条路。
    """
    if ocr is None or (rerender is None and image is None):
        return None

    def read_boxes(data: bytes) -> str:
        words = [
            normalize_text(box.text) for box in ocr.recognize_image_boxes(data) if box.text.strip()
        ]
        return " ".join(words).strip()

    def read(bbox: tuple[float, float, float, float]) -> str:
        # 原图裁格内完全没有墨迹就不必 OCR：长表格尾部大片空白格逐格认字会把
        # 两页扫描件拖到一分钟。留 235 的余量，浅灰字/细笔仍会进入识别。
        if image is not None:
            probe = image.crop(
                (
                    int(bbox[0]) + 3,
                    int(bbox[1]) + 3,
                    max(int(bbox[0]) + 4, int(bbox[2]) - 3),
                    max(int(bbox[1]) + 4, int(bbox[3]) - 3),
                )
            )
            size = probe.size
            if size[0] >= 4 and size[1] >= 4 and not any(probe.convert("L").histogram()[:236]):
                return ""
        if rerender is not None:
            data = rerender(bbox)
            text = read_boxes(data) if data else ""
            if text or image is None:
                return text
        source = image
        if source is None:
            return ""
        left, top = int(bbox[0]) + 2, int(bbox[1]) + 2
        right, bottom = int(bbox[2]) - 2, int(bbox[3]) - 2
        if right - left < 8 or bottom - top < 8:
            return ""
        crop = source.crop((left, top, right, bottom))
        scale = 0.7
        crop = crop.resize(
            (max(1, int(crop.width * scale)), max(1, int(crop.height * scale))),
            Image.Resampling.LANCZOS,
        )
        buffer = io.BytesIO()
        crop.save(buffer, format="PNG")
        return read_boxes(buffer.getvalue())

    return read


_ROMAN = set("IVX")
_ROMAN_DIGITS = set("1lI|")


def _roman_reader(ocr, rerender):
    """罗马数字列的专用读字器：先加粗再缩小，专治裸竖笔。

    `III` 三个细竖笔在任何缩放下都会被 Windows OCR 判成非文本（0.35–3 倍全档试过），
    只有先做 5×5 最大值滤波把笔画加粗、再缩到 0.3 倍，才读得出 `111`——交给
    :func:`_fix_roman_column` 就变回 `III`。代价是它只认得出「粗竖笔」这一种形状，
    所以只在**已经确认是罗马数字列**的空格上用。
    """
    if ocr is None or rerender is None:
        return None

    def read(bbox: tuple[float, float, float, float]) -> str:
        try:
            data = rerender(bbox)
            crop = Image.open(io.BytesIO(data)).convert("RGB")
        except Exception:  # 重渲失败就当没认到
            return ""
        if crop.width < 6 or crop.height < 6:
            return ""
        crop = crop.filter(ImageFilter.MaxFilter(5))
        crop = crop.resize(
            (max(1, int(crop.width * 0.3)), max(1, int(crop.height * 0.3))),
            Image.Resampling.LANCZOS,
        )
        buffer = io.BytesIO()
        crop.save(buffer, format="PNG")
        try:
            boxes = ocr.recognize_image_boxes(buffer.getvalue())
        except Exception:
            return ""
        return normalize_text(" ".join(box.text for box in boxes if box.text.strip()))

    return read


def _fill_roman_blanks(
    grid: TableGrid, roots: list[int], matrix: list[list[str]], roman_reader
) -> None:
    """罗马数字列里的空格用加粗读字器抢救一次（病历 p13 的 `III`）。

    只在「这一列已经有两个以上多字母罗马数字」时动手，且认出来的东西必须全由
    `IVX` 或竖笔字符（`1`/`l`/`I`/`|`）组成——否则不加。这样即使滤波器把表格线
    也认出来，也落不进矩阵。
    """
    if roman_reader is None or not matrix:
        return
    try:
        boxes = _merged_boxes(grid)
    except Exception:  # 拿不到格框就不补
        return
    columns = grid.columns
    for column in range(columns):
        stripped = ["".join(matrix[row][column].split()) for row in range(len(matrix))]
        # 「罗马样」= 全由 IVX 或竖笔字符组成；证据要有一个**多字母**罗马数字（`IV`/`VI`），
        # 纯数字列（`1`/`11`）不算——它们可能只是普通序号。
        roman_like = [
            text
            for text in stripped
            if text and all(char in _ROMAN or char in _ROMAN_DIGITS for char in text)
        ]
        evidence = [
            text for text in roman_like if len(text) >= 2 and all(char in _ROMAN for char in text)
        ]
        if not evidence or len(roman_like) < 2:
            continue
        for row, text in enumerate(stripped):
            root = roots[row * columns + column]
            if text or root != row * columns + column:
                continue
            bbox = boxes.get(root)
            if bbox is None:
                continue
            try:
                got = "".join(roman_reader(bbox).split())
            except Exception:  # 单格失败就当空格
                continue
            if got and all(char in _ROMAN or char in _ROMAN_DIGITS for char in got):
                matrix[row][column] = got


def _fix_roman_column(matrix: list[list[str]]) -> None:
    """把「整列都是罗马数字」的列里 `11`/`111` 认回 `II`/`III`。

    OCR 对裸竖笔的 `I` 一律读成数字 `1`（病历 p13 的 `II`→`11`、`III`→`111`），
    逐格重渲也分不清。判据看列内上下文：同一列里已经有 `IV`/`VI` 这类多字母罗马数字，
    说明这一列装的就是罗马序号，那么全是 `1`/`l`/`|` 的格子只能是 `I` 的连写。
    只看单字母（`V`）不做数——避免把真数字列改坏。
    """
    if not matrix:
        return
    columns = max(len(row) for row in matrix)
    for column in range(columns):
        texts = [row[column] if column < len(row) else "" for row in matrix]
        stripped = ["".join(text.split()) for text in texts]
        evidence = [
            text
            for text in stripped
            if len(text) >= 2 and all(char in _ROMAN for char in text) and text != "II"
        ]
        if not evidence:
            continue
        for index, text in enumerate(stripped):
            if len(text) < 2 or not all(char in _ROMAN_DIGITS for char in text):
                continue
            row = matrix[index]
            if column < len(row):
                row[column] = "I" * len(text)


def _matrix_and_merges_from_grid_object(
    image: Image.Image, grid: TableGrid, cells: list[CellText], ocr=None, rerender=None
) -> _TableBuild:
    reader = _blank_reader(ocr, rerender, image)
    build = _matrix_and_merges_from_grid(
        grid,
        _split_spanning_cells(grid, cells, reader),
        reader,
        _roman_reader(ocr, rerender),
    )
    matrix = build.matrix

    def fix_roman() -> None:
        _fix_roman_column(matrix)
        if build.layout is not None:
            _fix_roman_column(build.layout.matrix)

    if ocr is None or rerender is None:
        fix_roman()
        return build
    # 能逐格重认时，矩阵「行数明显少于网格行数」就说明整行被压缩掉了（空白表单只有表头
    # 一行有字，数据行全空），交给 refine 逐格重认能把这些空行认回来。
    # 只有矩阵已经铺满网格时才直接用，避免 p59 那类报告表被拼图重认搞坏。
    if matrix and len(matrix) >= max(2, (grid.rows + 1) // 2):
        fix_roman()
        return build
    refined = refine_matrix(image, grid, cells, ocr, rerender)
    if not refined:
        fix_roman()
        return build
    # 质量闸门：重认后字数比原块在格内的字数掉太多，说明拼图在坏图上丢了字
    # （病历 JPEG q50 实测 23% → 51%），宁可退回原矩阵。
    inside = sum(
        len(cell.text.strip())
        for cell in cells
        if grid.left <= (cell.bbox[0] + cell.bbox[2]) / 2 <= grid.right
        and grid.top <= (cell.bbox[1] + cell.bbox[3]) / 2 <= grid.bottom
    )
    got = sum(len(value.strip()) for row in refined for value in row)
    if inside > 0 and got < inside * REFINE_MIN_GAIN:
        fix_roman()
        return build
    _fix_roman_column(refined)
    # refine 只按格重认，没有保留交错列几何（列数/宽度都变了）；版面矩阵留空，
    # 由落版器退回等宽列。
    return _TableBuild(refined, (), None)


def _matrix_from_grid_object(
    image: Image.Image, grid: TableGrid, cells: list[CellText], ocr=None, rerender=None
) -> list[list[str]]:
    return _matrix_and_merges_from_grid_object(image, grid, cells, ocr, rerender).matrix


def _single_table_result(
    image: Image.Image,
    cells: list[CellText],
    ocr=None,
    rerender=None,
    threshold: int = INK_THRESHOLD,
) -> _TableBuild:
    grid = detect_grid(image, threshold)
    if grid is None:
        return _TableBuild()
    build = _matrix_and_merges_from_grid_object(image, grid, cells, ocr, rerender)
    return build if build.matrix else _TableBuild()


def _single_table(
    image: Image.Image,
    cells: list[CellText],
    ocr=None,
    rerender=None,
    threshold: int = INK_THRESHOLD,
) -> list[list[str]] | None:
    return _single_table_result(image, cells, ocr, rerender, threshold).matrix or None


def _multi_tables(
    image: Image.Image,
    cells: list[CellText],
    ocr=None,
    rerender=None,
    threshold: int = INK_THRESHOLD,
) -> list[list[list[str]]]:
    """一页多表：按竖线纵向分段，逐段建表。

    只有确实切成**两张以上**有效表时才采信：报告类页面里零散的分隔线与正文笔画
    也能凑出一段 2–3 列的假网格，采信它会把原本 0.2% 的页打到 70%
    （可信数据空间行动计划实测）。
    """
    segments = detect_grids(image, cells=cells, threshold=threshold)
    if len(segments) < 2:
        return []
    tables = []
    for segment in segments:
        matrix = _matrix_from_grid_object(image, segment, cells, ocr, rerender)
        if matrix:
            tables.append(matrix)
    return tables if len(tables) >= 2 else []


def _stack_tables(tables: list[list[list[str]]]) -> list[list[str]]:
    """多表按顺序上下拼接，短的补空列（空串会被上层当空格过滤掉）。"""
    if not tables:
        return []
    if len(tables) == 1:
        return tables[0]
    columns = max(len(row) for table in tables for row in table)
    return [row + [""] * (columns - len(row)) for table in tables for row in table]


def _recover_faint_tables_result(
    image: Image.Image,
    cells: list[CellText],
    ocr=None,
    rerender=None,
) -> _TableBuild:
    """低清/近白底浅灰框线：先按 220，再按纸张底色自适应阈值重建。"""
    thresholds = [FAINT_INK_THRESHOLD]
    adaptive = _adaptive_faint_threshold(image)
    if adaptive > FAINT_INK_THRESHOLD:
        thresholds.append(adaptive)
    for threshold in thresholds:
        if not _has_faint_line_signal(image, threshold):
            continue
        build = _single_table_result(image, cells, ocr, rerender, threshold)
        if build.matrix:
            return build
        tables = _multi_tables(image, cells, ocr, rerender, threshold)
        if tables:
            return _TableBuild(_stack_tables(tables), (), None)
    return _TableBuild()


def _recover_faint_tables(
    image: Image.Image,
    cells: list[CellText],
    ocr=None,
    rerender=None,
) -> list[list[str]]:
    """低清浅灰框线在高灰度阈值下重建；几何/空表校验仍由各网格构造函数把关。"""
    return _recover_faint_tables_result(image, cells, ocr, rerender).matrix


def _recognize(ocr, image: Image.Image) -> list[CellText]:
    """整图重认一次，返回文本块（坐标就是这张图的坐标）。"""
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    try:
        boxes = ocr.recognize_image_boxes(buffer.getvalue())
    except Exception:  # 认不出来就退回原坐标系
        return []
    return [
        CellText(normalize_text(box.text), box.bbox)
        for box in boxes
        if box.bbox is not None and box.text.strip()
    ]


def _aligned_reocr(cells: list[CellText], straightened: Image.Image, ocr) -> list[CellText] | None:
    """摆正整页重认，只在字数没有明显变少时采用。"""
    if ocr is None:
        return None
    aligned = _recognize(ocr, straightened)
    before = sum(len(cell.text.strip()) for cell in cells)
    after = sum(len(cell.text.strip()) for cell in aligned)
    if aligned and after >= before * 0.95:
        return aligned
    return None


def _has_grid_candidate(image: Image.Image, cells: list[CellText]) -> bool:
    """摆正图上是否还存在框线候选；纯文本页据此跳过整页重认。"""
    try:
        grid = detect_grid(image, SOFT_INK_THRESHOLD)
        if grid is not None:
            # 圆角框、公式边框等假网格可能骗过线检测，但整页只有一两个文本框落在
            # 网格里（考研数学扫描页实测 3×10 假网格仅占 1/64 个文本块），重认后
            # 也建不出表，直接跳过这次整页 OCR。OCR 本身失败（<2 个文本块）时
            # 仍允许重认抢救。
            if len(cells) < 2:
                return True
            occupied, _ = _occupied_roots(grid, cells)
            if len(occupied) >= 2:
                return True
        return bool(detect_grids(image, cells=cells, threshold=SOFT_INK_THRESHOLD))
    except Exception:
        return True


def _clean_page(image: Image.Image, page_image) -> Image.Image:
    """取干净整页图做扫描；尺寸不一致（旋转/缩放后的位图）时退回原图。"""
    try:
        clean = page_image if isinstance(page_image, Image.Image) else None
        if clean is None:
            clean = Image.open(io.BytesIO(page_image))
            clean.load()
    except Exception:  # 干净图坏了就按原图走
        return image
    if clean.size != image.size:
        return image
    return clean.convert(image.mode)


def _table_build_from_image_bytes(
    image_bytes: bytes, cells: list[CellText], ocr=None, rerender=None, page_image=None
) -> _TableBuild:
    try:
        opened = Image.open(io.BytesIO(image_bytes))
        opened.load()
    except Exception:  # 图坏了就当没表格，交给上层回退
        return _TableBuild()

    image: Image.Image = opened
    if page_image is not None:
        image = _clean_page(image, page_image)

    build = _single_table_result(image, cells, ocr, rerender)
    if build.matrix:
        return build

    # 倾斜扫描件：竖线在逐行扫描里断成小段，一根线都找不到。先摆正再试一次。
    straightened, angle, center = _straighten(image)
    if not angle:
        # 矢量重渲存在时，常规阈值的一页多表分段可直接使用；低清浅灰扫描再走高阈值兜底。
        if rerender is not None:
            tables = _multi_tables(image, cells, ocr, rerender)
            if tables:
                return _TableBuild(_stack_tables(tables), (), None)
        return _recover_faint_tables_result(image, cells, ocr, rerender)
    rotated = rotate_cells(cells, angle, center)
    # 先用坐标旋转结果建表：绝大多数倾斜 0.5–1° 的扫描页旋转框已能正确重建，
    # 而无条件整页重认每页要多花数秒；只有旋转框建不出表时才重认摆正图。
    build = _single_table_result(straightened, rotated, ocr, rerender, SOFT_INK_THRESHOLD)
    if build.matrix:
        aligned = _aligned_reocr(cells, straightened, ocr)
        if aligned is not None:
            realigned = _single_table_result(
                straightened, aligned, ocr, rerender, SOFT_INK_THRESHOLD
            )
            if realigned.matrix:
                return realigned
        return build
    tables = _multi_tables(straightened, rotated, ocr, rerender, SOFT_INK_THRESHOLD)
    if tables:
        aligned = _aligned_reocr(cells, straightened, ocr)
        if aligned is not None:
            realigned_multi = _multi_tables(
                straightened, aligned, ocr, rerender, SOFT_INK_THRESHOLD
            )
            if realigned_multi:
                return _TableBuild(_stack_tables(realigned_multi), (), None)
        return _TableBuild(_stack_tables(tables), (), None)
    # 一页多表需要「坐标系可信」。没倾斜时只有调用方能按矢量层重渲才可信。
    # 先试原图多表与浅灰框线，这两条在旧流程里就用原 cells，不受摆正重认影响。
    if rerender is not None:
        tables = _multi_tables(image, cells, ocr, rerender)
        if tables:
            return _TableBuild(_stack_tables(tables), (), None)
    recovered = _recover_faint_tables_result(image, cells, ocr, rerender)
    if recovered.matrix:
        return recovered
    # 摆正图上确实有框线候选时才整页重认：文字在摆正图上更准（斜 0.7° 会把
    # 「药品名称」读成「药品口名称」），但无网格的纯文本页重认只是白花数秒。
    if ocr is not None and _has_grid_candidate(straightened, rotated):
        aligned = _recognize(ocr, straightened)
        before = sum(len(cell.text.strip()) for cell in cells)
        after = sum(len(cell.text.strip()) for cell in aligned)
        if aligned and after >= before * 0.95:
            build = _single_table_result(straightened, aligned, ocr, rerender, SOFT_INK_THRESHOLD)
            if build.matrix:
                return build
            tables = _multi_tables(straightened, aligned, ocr, rerender, SOFT_INK_THRESHOLD)
            if tables:
                return _TableBuild(_stack_tables(tables), (), None)
    return _TableBuild()


def matrix_and_merges_from_image_bytes(
    image_bytes: bytes, cells: list[CellText], ocr=None, rerender=None, page_image=None
) -> tuple[list[list[str]], tuple[tuple[int, int, int, int], ...]]:
    """同 :func:`matrix_from_image_bytes`，同时返回合并区（Word 真合并用）。"""
    build = _table_build_from_image_bytes(image_bytes, cells, ocr, rerender, page_image)
    return build.matrix, build.merges


def table_layout_from_image_bytes(
    image_bytes: bytes, cells: list[CellText], ocr=None, rerender=None, page_image=None
) -> TableLayout:
    """同 :func:`matrix_and_merges_from_image_bytes`，另带像素列宽/行高的版面矩阵。

    版面矩阵保留「被有字合并区吸收的交错空列」与真实列宽行高，供 Word 落版保持源表
    比例；归约矩阵（删空行/空列）仍由 :func:`matrix_and_merges_from_image_bytes` 提供。
    """
    build = _table_build_from_image_bytes(image_bytes, cells, ocr, rerender, page_image)
    if build.layout is not None:
        return build.layout
    return TableLayout(build.matrix, build.merges)


def matrix_from_image_bytes(
    image_bytes: bytes, cells: list[CellText], ocr=None, rerender=None, page_image=None
) -> list[list[str]]:
    """渲染图 + 文本块 → 表格；检不出框线时返回空列表。

    ``ocr`` 与 ``rerender`` 用来救「空白表单表头被 OCR 连成一块」：前者按格重认，
    后者让每格从 PDF 矢量层按高 dpi 重出图。见 :func:`refine_matrix`。

    ``page_image`` 是同尺寸的干净整页图（PDF 矢量层重渲，不经过 JPEG 与旋转插值）。
    扫描用的位图在 JPEG q50 下 1 px 细线几乎被抹平，段划分会把两张相邻表并成一张
    （病历模板 jpeg-50 实测 12.05% → 62.65%）；此时线检测改在干净图上做，文本块
    坐标仍与位图一一对应。
    """
    return matrix_and_merges_from_image_bytes(image_bytes, cells, ocr, rerender, page_image)[0]
