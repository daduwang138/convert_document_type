"""从表格截图重建行列：OCR 行框 → 行聚类 + 列投影切分。

不依赖框线检测：把 OCR 得到的每个文本块当作一个"格子内容"，用纵向投影找出
列与列之间的空白带，再用横向中心把块归到对应列。规整的截图/扫描件效果好，
倾斜、跨列合并、手写表格仍会出错——所以能力标签是「尽力还原」。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from statistics import median

# 同一行内文本块的纵向中心差不超过行高的这个比例，视为同一行。
ROW_TOLERANCE = 0.8
# 列间空白至少要有这么宽（按行高倍数）才切开，避免把同一格内的字拆开。
COLUMN_GAP_FACTOR = 0.55
MIN_ROWS = 2
MIN_COLUMNS = 2

_CJK_GAP = re.compile(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])")


@dataclass(frozen=True)
class CellText:
    text: str
    bbox: tuple[float, float, float, float]


def normalize_text(text: str) -> str:
    """Windows OCR 会把中文按字拆开并用空格连接，这里还原成正常文本。"""
    return _CJK_GAP.sub("", text).strip()


def _center_y(cell: CellText) -> float:
    return (cell.bbox[1] + cell.bbox[3]) / 2


def _height(cell: CellText) -> float:
    return max(cell.bbox[3] - cell.bbox[1], 1.0)


def _group_rows(cells: list[CellText], row_height: float) -> list[list[CellText]]:
    rows: list[list[CellText]] = []
    for cell in sorted(cells, key=_center_y):
        if rows:
            anchor = sum(_center_y(item) for item in rows[-1]) / len(rows[-1])
            if abs(_center_y(cell) - anchor) <= row_height * ROW_TOLERANCE:
                rows[-1].append(cell)
                continue
        rows.append([cell])
    for row in rows:
        row.sort(key=lambda item: item.bbox[0])
    return rows


def _column_bounds(cells: list[CellText], gap: float) -> list[tuple[float, float]]:
    """把所有文本块的 x 区间合并，被 gap 以上空白隔开的就是不同列。"""
    spans = sorted((cell.bbox[0], cell.bbox[2]) for cell in cells)
    merged: list[list[float]] = []
    for start, end in spans:
        if merged and start <= merged[-1][1] + gap:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(item[0], item[1]) for item in merged]


def _column_index(bounds: list[tuple[float, float]], center: float) -> int:
    best = 0
    best_distance = float("inf")
    for index, (start, end) in enumerate(bounds):
        if start <= center <= end:
            return index
        distance = min(abs(center - start), abs(center - end))
        if distance < best_distance:
            best_distance = distance
            best = index
    return best


def build_matrix(cells: list[CellText]) -> list[list[str]]:
    """文本块 → 二维表格；识别不出规整行列时返回空列表。"""
    usable = [cell for cell in cells if cell.text.strip()]
    if len(usable) < 4:
        return []
    row_height = median(_height(cell) for cell in usable)
    rows = _group_rows(usable, row_height)
    bounds = _column_bounds(usable, row_height * COLUMN_GAP_FACTOR)
    if len(rows) < MIN_ROWS or len(bounds) < MIN_COLUMNS:
        return []

    matrix: list[list[str]] = []
    for row in rows:
        line = ["" for _ in bounds]
        for cell in row:
            center = (cell.bbox[0] + cell.bbox[2]) / 2
            index = _column_index(bounds, center)
            text = normalize_text(cell.text)
            line[index] = f"{line[index]} {text}".strip() if line[index] else text
        if any(item for item in line):
            matrix.append(line)
    return matrix if len(matrix) >= MIN_ROWS else []


def build_matrix_with_image(image_bytes: bytes, cells: list[CellText]) -> list[list[str]]:
    """优先按框线重建（跨行单元格不会被拆散），无框线时依次回退结构与投影聚类。

    无框线的报告表（只有排版间距）先后试过「全宽空白带切行」与「按列聚类」的规则法，
    对可信数据空间发展报告 / 云计算白皮书一分未提（cell CER 0.6398 / 0.8395 不变），
    这类表格必须靠结构识别模型——见 :func:`build_table_with_image`。
    """
    return build_table_with_image(image_bytes, cells)[0]


def build_table_with_image(
    image_bytes: bytes, cells: list[CellText]
) -> tuple[list[list[str]], tuple[tuple[int, int, int, int], ...]]:
    """同 :func:`build_matrix_with_image`，但同时返回合并区（供 Word/XLSX 真合并）。

    三条路径的优先级有实测依据（26 份公开样本、cell CER 加权）：

    1. 画了框线的表：``ruling_grid`` 的几何最准，跨行合并也不会拆散；
    2. 没框线但列间空白规整：投影聚类（``build_matrix``）比模型更稳，
       带表格.pdf / 申报评审信息 p5 这类样本上规则法 CER 低于模型；
    3. 以上都出不来表（真实报告里大量「只有排版间距」的表）：交给 SLANet+ 结构模型，
       可信数据空间 p38 从「0 格」变 cell CER 2.45%、全国数据资源 p18 从 0 格变 11.63%。
       TableFormer（TEDS 93.6，177 MB）默认关闭——见 :mod:`tableformer` 里的实测记录。
    """
    from .ruling_grid import matrix_from_image_bytes

    matrix = matrix_from_image_bytes(image_bytes, cells)
    if matrix:
        return matrix, ()
    matrix = build_matrix(cells)
    if matrix:
        return matrix, ()
    from . import tableformer
    from .learned_table import structure_from_image_bytes

    if tableformer.available():
        structure = tableformer.structure_from_image_bytes(image_bytes, cells)
        if structure is not None:
            return structure.values, structure.merges
    structure = structure_from_image_bytes(image_bytes, cells)
    if structure is None:
        return [], ()
    return structure.values, structure.merges


def extract_tables(pages) -> list[list[list[str]]]:
    """逐页重建表格；每页最多返回一张表。"""
    tables: list[list[list[str]]] = []
    for page in pages:
        cells = [
            CellText(text=box.text, bbox=box.bbox)
            for box in page.boxes
            if box.bbox is not None and box.text.strip()
        ]
        matrix = build_matrix(cells)
        if matrix:
            tables.append(matrix)
    return tables
