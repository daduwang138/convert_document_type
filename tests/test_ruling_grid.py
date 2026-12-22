"""按框线重建表格：跨行单元格不能被拆成多行。"""

from __future__ import annotations

import io

from PIL import Image, ImageDraw

from convert_tool.infrastructure.tables.image_table import CellText, build_matrix_with_image
from convert_tool.infrastructure.tables.ruling_grid import (
    TableGrid,
    _adaptive_faint_threshold,
    _blank_reader,
    _fill_blanks,
    _group_parallel,
    _guarded_grid,
    _order_cell_items,
    detect_grid,
    estimate_skew,
    matrix_and_merges_from_image_bytes,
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


def test_near_white_faint_lines_are_recovered_and_threshold_is_capped():
    """灰度 235 框线在 220 阈值漏检；自适应阈值能找回，但不能越过假线风险上限 242。"""
    assert _adaptive_faint_threshold(Image.new("RGB", (WIDTH, HEIGHT), "white")) == 242
    image = _grid_image(line_fill=(235, 235, 235))
    assert detect_grid(Image.open(io.BytesIO(image))) is None
    matrix = matrix_from_image_bytes(image, _cells())
    assert matrix[0] == ["基本要素", "主要方面", "重点内容"]
    assert "进行身份认证" in matrix[1][2]


def test_blank_reader_skips_cells_without_ink():
    """空白格不做 OCR：长表格尾部大片空格的逐格补认只浪费时间。"""
    from convert_tool.domain.value_objects import OcrLine

    calls: list[bytes] = []

    class CountingOcr:
        def recognize_image_boxes(self, data: bytes):
            calls.append(data)
            return (OcrLine(text="7", bbox=(0, 0, 10, 10)),)

    reader = _blank_reader(CountingOcr(), None, Image.new("RGB", (100, 100), "white"))
    assert reader((10, 10, 80, 60)) == ""
    assert calls == []

    marked = Image.new("RGB", (100, 100), "white")
    ImageDraw.Draw(marked).rectangle((30, 25, 40, 40), fill="black")
    reader = _blank_reader(CountingOcr(), None, marked)
    assert reader((10, 10, 80, 60)) == "7"
    assert len(calls) == 1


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


def test_matrix_and_merges_keep_vertical_merged_column():
    """整列跨行合并的单元格应返回矩形合并区，供 Word 真合并。"""
    image = _merged_header_image()
    cells = [
        CellText("项目", (60, 60, 160, 110)),
        CellText("A", (200, 60, 300, 110)),
        CellText("B", (340, 60, 440, 110)),
        CellText("C", (480, 60, 540, 110)),
        CellText("1", (200, 150, 300, 200)),
        CellText("2", (340, 150, 440, 200)),
        CellText("3", (480, 150, 540, 200)),
        CellText("4", (200, 240, 300, 290)),
        CellText("5", (340, 240, 440, 290)),
        CellText("6", (480, 240, 540, 290)),
        CellText("7", (200, 320, 300, 350)),
        CellText("8", (340, 320, 440, 350)),
        CellText("9", (480, 320, 540, 350)),
    ]
    matrix, merges = matrix_and_merges_from_image_bytes(image, cells)
    assert len(matrix) == 4
    assert (0, 0, 3, 0) in merges


def test_matrix_and_merges_keep_horizontal_merged_cell():
    """行内缺竖线是真正的跨列合并，不能硬切成两格重复或拆碎文字。"""
    image = Image.new("RGB", (WIDTH, HEIGHT), "white")
    drawer = ImageDraw.Draw(image)
    lefts = [40, 200, 360, 520]
    tops = [40, 140, 240, 320]
    for left_index, left in enumerate(lefts):
        if left_index == 2:
            # 第 2 列竖线在第二行断开 → 第二行后两列合并为一个单元格。
            drawer.line((left, tops[0], left, tops[1]), fill="black", width=2)
            drawer.line((left, tops[2], left, tops[3]), fill="black", width=2)
        else:
            drawer.line((left, tops[0], left, tops[-1]), fill="black", width=2)
    for top in tops:
        drawer.line((lefts[0], top, lefts[-1], top), fill="black", width=2)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    cells = [
        CellText("列一", (60, 60, 160, 110)),
        CellText("列二", (220, 60, 320, 110)),
        CellText("列三", (380, 60, 480, 110)),
        CellText("甲", (60, 170, 160, 215)),
        CellText("跨列说明", (210, 170, 500, 215)),
        CellText("乙", (60, 260, 160, 300)),
        CellText("丙", (220, 260, 320, 300)),
        CellText("丁", (380, 260, 480, 300)),
    ]
    matrix, merges = matrix_and_merges_from_image_bytes(buffer.getvalue(), cells)
    assert (1, 1, 1, 2) in merges
    assert matrix[1][1] == "跨列说明"
    assert matrix[1][2] == ""


def test_matrix_rejects_grid_with_too_many_empty_rows():
    """内部空行过多说明横线把行切错了，宁可不要这个网格。"""
    grid = detect_grid(Image.open(io.BytesIO(_grid_image())))
    assert grid is not None
    sparse = [
        CellText("只有第一行", (60, 60, 200, 100)),
        CellText("和第三行", (60, 300, 200, 340)),
    ]
    assert matrix_from_grid(grid, sparse) == []


def test_group_parallel_bridges_crossing_gap_but_keeps_real_merge_gap():
    """A3 扫描试卷成绩表：竖线在横线交点断 4px，经字节取整成 16px，仍要接回。

    真实跨行合并区缺一整行高（数十 px），不能被当成断口误桥上。
    """
    bridged = _group_parallel([(938.0, 200, 420), (938.0, 436, 700)])
    assert bridged == [(938.0, 200, 700)]
    split = _group_parallel([(938.0, 200, 420), (938.0, 480, 700)])
    assert split == [(938.0, 200, 420), (938.0, 480, 700)]


def test_order_cell_items_sorts_jittered_numbers_by_x_within_row():
    """同一合并区里数字的 y 有 1–4px 抖动，不能按 (y, x) 打乱 0/5/20/11/1 顺序。"""
    items = [
        CellText("20", (900, 101, 950, 120)),
        CellText("5", (400, 99, 440, 118)),
        CellText("11", (1200, 102, 1260, 121)),
        CellText("0", (100, 96, 140, 115)),
        CellText("1", (1600, 98, 1630, 117)),
    ]
    assert [item.text for item in _order_cell_items(items)] == ["0", "5", "20", "11", "1"]


def test_fill_blanks_does_not_write_into_covered_merged_cell(monkeypatch):
    """合并区根下标在右下格时，补空只能写锚点格（左上），不能在覆盖格再认一遍。"""
    from convert_tool.infrastructure.tables import ruling_grid

    grid = TableGrid(
        xs=[0.0, 100.0, 200.0], ys=[0.0, 100.0], left=0.0, right=200.0, top=0.0, bottom=100.0
    )
    monkeypatch.setattr(ruling_grid, "_merged_boxes", lambda _grid: {1: (0.0, 0.0, 200.0, 100.0)})
    calls: list[tuple[float, float, float, float]] = []

    def reader(bbox):
        calls.append(bbox)
        return "重复"

    matrix = [["0", ""]]
    filled = _fill_blanks(grid, [1, 1], matrix, reader, anchors={1: (0, 0)})
    assert filled == set()
    assert calls == []
    assert matrix == [["0", ""]]


def test_guarded_grid_accepts_14_columns_union_from_staggered_merges():
    """A3 试卷分析表：上下信息栏/7 列成绩块/签章栏交错，并集 14 列不能被 12 列上限丢掉。"""
    xs = [float(index * 100) for index in range(15)]
    grid = _guarded_grid(
        xs,
        [0.0, 100.0, 200.0],
        [],
        [],
        2000,
        400,
        0.0,
        1400.0,
    )
    assert grid is not None
    assert grid.columns == 14


def test_short_stepped_row_separator_is_not_merged_vertically():
    """A3 试卷表「人数 / 百分比」：左半段行线只有标签列宽、且比右半段低 6px。

    短于 20% 图宽的左半段会被 ``_scan_lines`` 过滤，不补回来的话并查集会把
    「人数」「百分比」并成一个跨两行的合并单元格。
    """
    width, height = 1600, 800
    image = Image.new("RGB", (width, height), "white")
    drawer = ImageDraw.Draw(image)
    xs = [100, 300, 700, 1100, 1500]
    top, header, split, bottom = 100, 220, 360, 480
    for x in xs:
        drawer.line((x, top, x, bottom), fill="black", width=2)
    for y in (top, header, bottom):
        drawer.line((xs[0], y, xs[-1], y), fill="black", width=2)
    # 标签列里的行线只有 200px（12.5% 图宽），并且比右侧行线低 6px
    drawer.line((xs[0], split + 6, xs[1], split + 6), fill="black", width=2)
    drawer.line((xs[1], split, xs[-1], split), fill="black", width=2)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    cells = [
        CellText("范围", (160, 140, 240, 190)),
        CellText("90分以上", (420, 140, 580, 190)),
        CellText("60分以下", (1220, 140, 1420, 190)),
        CellText("人数", (170, 270, 230, 320)),
        CellText("0", (470, 270, 500, 320)),
        CellText("5", (870, 270, 900, 320)),
        CellText("百分比", (150, 410, 250, 460)),
        CellText("0%", (460, 410, 520, 460)),
        CellText("13.5%", (860, 410, 960, 460)),
    ]
    matrix, merges = matrix_and_merges_from_image_bytes(buffer.getvalue(), cells)
    assert matrix == [
        ["范围", "90分以上", "", "60分以下"],
        ["人数", "0", "5", ""],
        ["百分比", "0%", "13.5%", ""],
    ]
    assert (1, 0, 2, 0) not in merges


def test_layout_keeps_staggered_sliver_columns_and_widths():
    """交错列线留下的空列（被合并区吸收）要保留在版面矩阵里，列宽才不丢。"""
    from convert_tool.infrastructure.tables import ruling_grid

    grid = TableGrid(
        xs=[0.0, 100.0, 120.0, 300.0, 400.0],
        ys=[0.0, 50.0, 100.0],
        left=0.0,
        right=400.0,
        top=0.0,
        bottom=100.0,
        h_lines=((0.0, 0, 400), (50.0, 0, 400), (100.0, 0, 400)),
        v_lines=(
            (0.0, 0, 100),
            (100.0, 50, 100),
            (120.0, 0, 50),
            (300.0, 0, 100),
            (400.0, 0, 100),
        ),
    )
    cells = [
        CellText("A", (40, 12, 70, 38)),
        CellText("C", (160, 12, 240, 38)),
        CellText("D", (330, 12, 370, 38)),
        CellText("E", (30, 62, 70, 88)),
        CellText("F", (160, 62, 240, 88)),
        CellText("G", (330, 62, 370, 88)),
    ]
    build = ruling_grid._matrix_and_merges_from_grid(grid, cells)
    assert build.matrix == [["A", "C", "D"], ["E", "F", "G"]]
    layout = build.layout
    assert layout is not None
    assert layout.matrix == [["A", "", "C", "D"], ["E", "", "F", "G"]]
    assert layout.column_widths == (100.0, 20.0, 180.0, 100.0)
    assert layout.row_heights == (50.0, 50.0)
    assert (0, 0, 0, 1) in layout.merges
    assert (1, 1, 1, 2) in layout.merges


def test_reversed_numeric_range_is_reread_from_cell_crop():
    """整页 OCR 把分数段 ``60-69`` 读成倒挂的 ``69-09``：按格重认修正。"""
    from convert_tool.infrastructure.tables import ruling_grid

    grid = TableGrid(
        xs=[0.0, 100.0, 200.0, 300.0],
        ys=[0.0, 60.0, 120.0],
        left=0.0,
        right=300.0,
        top=0.0,
        bottom=120.0,
        h_lines=((0.0, 0, 300), (60.0, 0, 300), (120.0, 0, 300)),
        v_lines=((0.0, 0, 120), (100.0, 0, 120), (200.0, 0, 120), (300.0, 0, 120)),
    )
    calls: list[tuple[float, float, float, float]] = []

    def reader(bbox):
        calls.append(bbox)
        return "60-69"

    cells = [
        CellText("分数段", (20, 15, 80, 45)),
        CellText("69-09", (120, 15, 180, 45)),
        CellText("60分以下", (220, 15, 280, 45)),
        CellText("0", (40, 75, 70, 105)),
        CellText("5", (130, 75, 160, 105)),
        CellText("1", (230, 75, 260, 105)),
    ]
    build = ruling_grid._matrix_and_merges_from_grid(grid, cells, blank_reader=reader)
    assert build.matrix[0][1] == "60-69"
    assert calls == [(100.0, 0.0, 200.0, 60.0)]
