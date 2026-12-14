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
from dataclasses import dataclass

from PIL import Image

from .image_table import CellText, normalize_text

# 灰度阈值：低于它算「墨」。
INK_THRESHOLD = 160
# 一条线的最短长度占图宽/图高的比例。
MIN_H_RUN_RATIO = 0.20
MIN_V_RUN_RATIO = 0.08
# 线宽上限（像素）：更粗的黑块是图片/底纹，不是线。
MAX_LINE_THICKNESS = 6
# 网格规模上限，超过就认为找错了。
MAX_CELLS = 200
# 网格尺寸门槛：列太少多半是正文双栏/页面边框，列太多是把多张表（或竖排表头）
# 并成了一张——这两种都回退投影聚类更稳。实测有效样本是 3 列 × 9 行。
MIN_COLUMNS = 3
MAX_COLUMNS = 12
MIN_ROWS = 3
# 倾斜纠正的下限：小于这个角度不值得旋转（也不该在这里兜底）。
MIN_SKEW = 0.2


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
    """把位置相邻的候选线合并成一条：返回 (位置, 起, 止)。"""
    merged: list[tuple[float, int, int]] = []
    for position, start, end in sorted(spans):
        if merged and position - merged[-1][0] <= MAX_LINE_THICKNESS:
            last_position, last_start, last_end = merged[-1]
            merged[-1] = (last_position, min(last_start, start), max(last_end, end))
            continue
        merged.append((position, start, end))
    return merged


def detect_grid(image: Image.Image, threshold: int = INK_THRESHOLD) -> TableGrid | None:
    """检出页面主表格的网格；没有框线表格时返回 None。

    行边界不能只取「接近全宽」的横线：真实表格里跨行合并区的行线只覆盖部分列。
    云计算白皮书 p59（18 行 4 列、一级指标跨 5–9 行）全宽横线只有 9 条，按全宽筛
    只剩 8 行、四列被压成两列，cell CER 一路飙到 83.95%。所以改成：竖线定列与纵向
    范围，再收该范围内所有「长过半格」的横线做行边界；合并仍由 :func:`_cell_groups`
    按每条线的实际跨度判断。
    """
    data, width, height, stride = _binary(image, threshold)
    if width < 40 or height < 40 or stride == 0:
        return None

    horizontal = _scan(data, width, height, stride, max(2, int(width * MIN_H_RUN_RATIO / 8)))
    transposed = Image.frombytes("1", (width, height), data).transpose(Image.Transpose.TRANSPOSE)
    transposed_data = transposed.tobytes()
    # 转置图的宽是原图的高，1-bit 每行 ceil(w/8) 字节；用 len//height 会在不能整除时
    # 差一个字节，整张图的行错位、竖线一条都扫不到（可信数据空间 p54 就是这样）。
    transposed_stride = (transposed.width + 7) // 8
    vertical = _scan(
        transposed_data,
        transposed.width,
        transposed.height,
        transposed_stride,
        max(2, int(height * MIN_V_RUN_RATIO / 8)),
    )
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
                if len(ys) >= MIN_ROWS + 1:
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
    if not (MIN_COLUMNS <= columns <= MAX_COLUMNS and rows >= MIN_ROWS):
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
    if not (MIN_COLUMNS <= columns <= MAX_COLUMNS and rows >= MIN_ROWS):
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


def _index_of(bounds: list[float], value: float) -> int:
    """value 落在第几个区间（0 起），越界时夹到首尾。"""
    for index in range(len(bounds) - 1):
        if value < bounds[index + 1]:
            return index
    return len(bounds) - 2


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


def matrix_from_grid(grid: TableGrid, cells: list[CellText]) -> list[list[str]]:
    """按网格把文本块落到单元格里；同格多行拼接，合并单元格并成一格。"""
    if grid.rows < MIN_ROWS or not MIN_COLUMNS <= grid.columns <= MAX_COLUMNS:
        return []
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
        cell_items.sort(key=lambda item: (item.bbox[1], item.bbox[0]))
        text = " ".join(normalize_text(item.text) for item in cell_items).strip()
        anchor_row, anchor_column = anchors[root_key]
        matrix[anchor_row][anchor_column] = text

    # 整行/整列都空时去掉（页眉装饰线、表格外的边框线常带出空行）；但内部空行
    # 过多说明横线把行切错了（摆正后的扫描件常见：2×N 条线里夹着假线，内容被挤到
    # 一半的行上），这种网格不如不要。
    empty_rows = sum(1 for line in matrix if not any(value for value in line))
    if empty_rows > max(1, int(len(matrix) * 0.3)):
        return []
    matrix = [line for line in matrix if any(value for value in line)]
    if len(matrix) < 2:
        return []
    keep_columns = [index for index in range(len(matrix[0])) if any(line[index] for line in matrix)]
    if len(keep_columns) < 2:
        return []
    return [[line[index] for index in keep_columns] for line in matrix]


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


def _matrix_from_page(image: Image.Image, cells: list[CellText]) -> list[list[str]]:
    grid = detect_grid(image)
    if grid is None:
        return []
    return matrix_from_grid(grid, cells)


def matrix_from_image_bytes(image_bytes: bytes, cells: list[CellText]) -> list[list[str]]:
    """渲染图 + 文本块 → 表格；检不出框线时返回空列表。"""
    try:
        image = Image.open(io.BytesIO(image_bytes))
        image.load()
    except Exception:  # noqa: BLE001 - 图坏了就当没表格，交给上层回退
        return []
    matrix = _matrix_from_page(image, cells)
    if matrix:
        return matrix

    # 倾斜扫描件：竖线在逐行扫描里断成小段，一根线都找不到。先摆正再试一次。
    straightened, angle, center = _straighten(image)
    if not angle:
        return []
    return _matrix_from_page(straightened, rotate_cells(cells, angle, center))
