"""按框线重建表格：跨行单元格不能被拆成多行。"""

from __future__ import annotations

import io

from PIL import Image, ImageDraw

from convert_tool.infrastructure.tables.image_table import CellText, build_matrix_with_image
from convert_tool.infrastructure.tables.ruling_grid import (
    detect_grid,
    estimate_skew,
    matrix_from_grid,
    matrix_from_image_bytes,
    rotate_cells,
)

WIDTH, HEIGHT = 600, 400
LEFTS = [40, 240, 420, 560]
TOPS = [40, 160, 280, 360]


def _grid_image(draw_lines: bool = True, line_fill: str = "black") -> bytes:
    image = Image.new("RGB", (WIDTH, HEIGHT), "white")
    if draw_lines:
        drawer = ImageDraw.Draw(image)
        for left in LEFTS:
            drawer.line((left, TOPS[0], left, TOPS[-1]), fill=line_fill, width=2)
        for top in TOPS:
            drawer.line((LEFTS[0], top, LEFTS[-1], top), fill=line_fill, width=2)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _cells() -> list[CellText]:
    """第三列第 2 行是一个「跨行段落型单元格」，OCR 会给出三行文本块。"""
    cells = [
        CellText("基本要素", (60, 60, 200, 100)),
        CellText("主要方面", (260, 60, 400, 100)),
        CellText("重点内容", (430, 60, 550, 100)),
        CellText("可信管控能力", (60, 180, 200, 220)),
        CellText("接入核验审查", (260, 180, 400, 220)),
        CellText("可信数据空间应提供参与方注册", (430, 180, 550, 200)),
        CellText("以及对其审核的能力并对参与方", (430, 200, 550, 220)),
        CellText("进行身份认证", (430, 220, 550, 240)),
        CellText("日志存证与溯源", (60, 300, 200, 340)),
        CellText("可信数据空间应具备追踪能力", (430, 300, 550, 340)),
    ]
    return cells


def test_detect_grid_finds_ruling_lines():
    grid = detect_grid(Image.open(io.BytesIO(_grid_image())))
    assert grid is not None
    assert grid.columns == 3
    assert grid.rows == 3


def test_faint_low_contrast_lines_are_recovered():
    """低清/JPEG 后浅灰框线在 160 阈值漏检，220 兜底仍应按网格落格。"""
    image = _grid_image(line_fill=(205, 205, 205))
    assert detect_grid(Image.open(io.BytesIO(image))) is None
    matrix = matrix_from_image_bytes(image, _cells())
    assert len(matrix) >= 2
    assert matrix[0] == ["基本要素", "主要方面", "重点内容"]


def test_matrix_from_grid_merges_multiline_cell():
    grid = detect_grid(Image.open(io.BytesIO(_grid_image())))
    assert grid is not None
    matrix = matrix_from_grid(grid, _cells())
    assert len(matrix) == 3
    assert matrix[0] == ["基本要素", "主要方面", "重点内容"]
    assert matrix[1][0] == "可信管控能力"
    merged = matrix[1][2]
    assert "参与方注册" in merged and "进行身份认证" in merged
    assert matrix[1][2].count("参与方") == 2  # 三行合到一格，不是三格


def test_build_matrix_with_image_falls_back_without_lines():
    """无框线的三线表/截图：框线分支要给 None，走投影聚类。"""
    image = _grid_image(draw_lines=False)
    assert detect_grid(Image.open(io.BytesIO(image))) is None
    matrix = build_matrix_with_image(image, _cells())
    assert len(matrix) >= 2


def test_text_outside_grid_is_ignored():
    grid = detect_grid(Image.open(io.BytesIO(_grid_image())))
    assert grid is not None
    cells = _cells() + [CellText("页脚说明", (60, 380, 200, 395))]
    matrix = matrix_from_grid(grid, cells)
    assert "页脚说明" not in " ".join(" ".join(row) for row in matrix)


def test_skewed_scan_is_straightened_before_rebuild():
    """扫描倾斜 1.5° 时逐行扫线会全断，必须先摆正再建表。"""
    angle = 1.5
    source = Image.open(io.BytesIO(_grid_image()))
    center = (source.width / 2, source.height / 2)
    skewed = source.rotate(angle, resample=Image.BICUBIC, center=center, fillcolor=(255, 255, 255))
    assert detect_grid(skewed) is None  # 违约前提：倾斜时扫不到完整线

    buffer = io.BytesIO()
    skewed.save(buffer, format="PNG")
    cells = rotate_cells(_cells(), angle, center)
    matrix = build_matrix_with_image(buffer.getvalue(), cells)
    assert matrix[0][:3] == ["基本要素", "主要方面", "重点内容"]
    assert "进行身份认证" in matrix[1][2]


def test_estimate_skew_reads_zero_on_upright_page():
    assert abs(estimate_skew(Image.open(io.BytesIO(_grid_image())))) < 0.5


def _merged_header_image() -> bytes:
    """4 列 × 4 行，第一列整列合并：列内行线只从第二列开始画。"""
    image = Image.new("RGB", (WIDTH, HEIGHT), "white")
    drawer = ImageDraw.Draw(image)
    lefts = [40, 180, 320, 460, 560]
    tops = [40, 130, 220, 310, 360]
    for left in lefts:
        drawer.line((left, tops[0], left, tops[-1]), fill="black", width=2)
    for index, top in enumerate(tops):
        start = lefts[1] if index not in (0, len(tops) - 1) else lefts[0]
        drawer.line((start, top, lefts[-1], top), fill="black", width=2)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_row_bounds_keep_short_merge_lines():
    """跨行合并区的行线只覆盖部分列，不能因为「不够全宽」就把整行丢掉。

    云计算白皮书附件三就是这种表：22 行里全宽线只有 9 条，按全宽筛会把 4 列压成 2 列。
    """
    grid = detect_grid(Image.open(io.BytesIO(_merged_header_image())))
    assert grid is not None
    assert grid.columns == 4
    assert grid.rows == 4
    assert min(item[2] - item[1] for item in grid.h_lines if item[0] > 60) < 400


def test_matrix_rejects_grid_with_too_many_empty_rows():
    """内部空行过多说明横线把行切错了，宁可不要这个网格。"""
    grid = detect_grid(Image.open(io.BytesIO(_grid_image())))
    assert grid is not None
    sparse = [
        CellText("只有第一行", (60, 60, 200, 100)),
        CellText("和第三行", (60, 300, 200, 340)),
    ]
    assert matrix_from_grid(grid, sparse) == []
