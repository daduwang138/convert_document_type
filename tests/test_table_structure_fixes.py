"""表格精度的几处结构性修正：跨列块切分、罗马数字列、两行小表、行锚不吃表外文字。

都是 2026-12-15 用真实样本撞出来的坑，这里用合成数据锁死，样本 PDF 不入库也能跑。
"""

from __future__ import annotations

import io

from PIL import Image, ImageDraw

from convert_tool.infrastructure.tables.image_table import CellText, build_matrix_anchored
from convert_tool.infrastructure.tables.ruling_grid import (
    TableGrid,
    _cell_groups,
    _consume_prefix,
    _fill_roman_blanks,
    _fix_roman_column,
    _split_spanning_cells,
    detect_grid,
    matrix_from_grid,
)


def _grid(columns: int = 3, rows: int = 2) -> TableGrid:
    """等宽等高的一张网格，只用来给落格与切分提供坐标。"""
    xs = [100.0 + 200.0 * index for index in range(columns + 1)]
    ys = [100.0 + 40.0 * index for index in range(rows + 1)]
    return TableGrid(
        xs=xs,
        ys=ys,
        left=xs[0],
        right=xs[-1],
        top=ys[0],
        bottom=ys[-1],
        h_lines=tuple((y, int(xs[0]), int(xs[-1])) for y in ys),
        v_lines=tuple((x, int(ys[0]), int(ys[-1])) for x in xs),
    )


def test_spanning_cell_split_at_pipe():
    """OCR 把中间那条竖线也读出来时（`药品名称|商品名`），段数对上就直接切。"""
    grid = _grid(columns=3, rows=2)
    cells = [CellText("药品名称|商品名", (300, 100, 700, 140))]

    def reader(_bbox):  # 不该被调用：竖线已经把答案给出来了
        raise AssertionError("带竖线的块不需要重新认字")

    pieces = _split_spanning_cells(grid, cells, reader)
    assert [piece.text for piece in pieces] == ["药品名称", "商品名"]
    assert pieces[0].bbox == (300, 100, 500, 140)
    assert pieces[1].bbox == (500, 100, 700, 140)


def test_spanning_cell_split_by_left_prefix():
    """没有竖线时用左段重认的**字数**切原串，右段沿用整块 OCR 原文。

    右段重认常把换行读反（`Snowflake…PolarDB、S`），所以只信左段的长度。
    """
    grid = _grid(columns=3, rows=2)
    cells = [
        CellText("数据服务云化部署比PolarDB、Snowflake等数据库服务的云化", (300, 100, 700, 140))
    ]

    def reader(_bbox):
        return "数据服务云化部署比"

    pieces = _split_spanning_cells(grid, cells, reader)
    assert [piece.text for piece in pieces] == [
        "数据服务云化部署比",
        "PolarDB、Snowflake等数据库服务的云化",
    ]


def test_spanning_header_split_by_average_advance():
    """窄表头重认识不准时按平均字宽反推切点：病历 p9 的 6/6/2。"""
    grid = TableGrid(
        xs=[100.0, 290.0, 484.0, 560.0],
        ys=[100.0, 140.0],
        left=100.0,
        right=560.0,
        top=100.0,
        bottom=140.0,
        h_lines=((100.0, 100, 560), (140.0, 100, 560)),
        v_lines=(
            (100.0, 100, 140),
            (290.0, 100, 140),
            (484.0, 100, 140),
            (560.0, 100, 140),
        ),
    )
    # 块宽 460 px、14 字 → 32.9 px/字，竖线在 290 / 484 处 → 6 / 6 / 2。
    cells = [CellText("开始服用时间停止服用时间备注", (100, 100, 560, 140))]
    pieces = _split_spanning_cells(grid, cells, lambda _bbox: "服用时门")
    assert [piece.text for piece in pieces] == ["开始服用时间", "停止服用时间", "备注"]
    assert pieces[0].bbox == (100.0, 100, 290.0, 140)


def test_spanning_cell_kept_when_block_does_not_fill_columns():
    """块只压住列的一部分（跨列长句、真合并格）时不许按字宽切。"""
    grid = _grid(columns=3, rows=2)
    cells = [CellText("开始服用时间停止服用时间备注", (300, 100, 460, 140))]
    pieces = _split_spanning_cells(grid, cells, lambda _bbox: "服用时门")
    assert [piece.text for piece in pieces] == ["开始服用时间停止服用时间备注"]


def test_spanning_cell_kept_when_pieces_too_short():
    """切点会切出单字段时放弃：一列只有 1 个字必然切错。"""
    grid = TableGrid(
        xs=[100.0, 300.0, 620.0],
        ys=[100.0, 140.0],
        left=100.0,
        right=620.0,
        top=100.0,
        bottom=140.0,
        h_lines=((100.0, 100, 620), (140.0, 100, 620)),
        v_lines=((100.0, 100, 140), (300.0, 100, 140), (620.0, 100, 140)),
    )
    cells = [CellText("左列只占一个字右边全是右列的内容", (300, 100, 620, 140))]
    pieces = _split_spanning_cells(grid, cells, lambda _bbox: "左")
    assert [piece.text for piece in pieces] == ["左列只占一个字右边全是右列的内容"]


def test_consume_prefix_does_not_eat_next_char():
    """切点要取最接近左段字数的那个：曾把右段开头的 `Pol` 一起吃掉。"""
    assert _consume_prefix("数据服务云化部署比PolarDB", "数据服务云化部署比", 3) == "PolarDB"


def test_roman_column_fixes_digit_reads():
    """列内已有 IV 这类多字母罗马数字时，`11`/`111` 只能是 `II`/`III`。"""
    matrix = [[""], ["11"], ["111"], ["IV"], [""]]
    _fix_roman_column(matrix)
    assert [row[0] for row in matrix] == ["", "II", "III", "IV", ""]


def test_roman_blanks_filled_from_bold_read():
    """罗马数字列的空格用加粗读字器补回 `III`；普通列与非法形状一格都不补。"""
    grid = _grid(columns=3, rows=3)
    roots = _cell_groups(grid)
    matrix = [["", "II", ""], ["", "", ""], ["", "IV", ""]]
    calls: list[tuple[float, float, float, float]] = []

    def roman_reader(bbox):
        calls.append(bbox)
        return "111"

    _fill_roman_blanks(grid, roots, matrix, roman_reader)
    assert matrix[1][1] == "111"
    assert matrix[0][1] == "II"
    assert matrix[0][0] == ""
    assert calls == [(300.0, 140.0, 500.0, 180.0)]


def test_roman_column_leaves_real_numbers_alone():
    """纯数字列（没有多字母罗马数字做证据）一格都不动。"""
    matrix = [["11"], ["111"], ["12"], ["V"]]
    _fix_roman_column(matrix)
    assert [row[0] for row in matrix] == ["11", "111", "12", "V"]


def _two_row_table() -> bytes:
    """2 行 4 列的小表：云计算白皮书 p60 的指标说明表就是这个形状。"""
    image = Image.new("RGB", (600, 200), "white")
    drawer = ImageDraw.Draw(image)
    lefts = [60, 180, 300, 420, 540]
    tops = [60, 130, 190]
    for left in lefts:
        drawer.line((left, tops[0], left, tops[-1]), fill="black", width=2)
    for top in tops:
        drawer.line((lefts[0], top, lefts[-1], top), fill="black", width=2)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_two_row_table_is_accepted():
    """两行的小表也要认：按 ≥3 行筛会整张丢给结构模型，模型把并排两列读成一格。"""
    grid = detect_grid(Image.open(io.BytesIO(_two_row_table())))
    assert grid is not None
    assert (grid.rows, grid.columns) == (2, 4)
    matrix = matrix_from_grid(
        grid,
        [
            CellText("数智云化水平", (70, 60, 170, 130)),
            CellText("数据服务云化部署比例", (190, 60, 290, 130)),
            CellText("PolarDB 等数据库", (310, 60, 410, 130)),
            CellText("智能计算服务云化比例", (190, 130, 290, 190)),
            CellText("AI 推理等智能计算", (310, 130, 410, 190)),
        ],
    )
    assert len(matrix) == 2
    assert matrix[0][0] == "数智云化水平"
    assert matrix[0][1] == "数据服务云化部署比例"
    assert matrix[1][1] == "智能计算服务云化比例"


def test_anchored_matrix_drops_title_and_page_number():
    """行锚重建只吃表格内的块：表标题在首行之上、页码在末行很远的下方。"""
    cells = [
        CellText("附件2：可信数据空间试点项目典型应用场景描述", (100, 20, 700, 50)),
        CellText("重点领域", (100, 100, 200, 130)),
        CellText("典型场景名称", (300, 100, 400, 130)),
        CellText("典型场景描述", (500, 100, 700, 130)),
        CellText("交通物流", (100, 200, 200, 230)),
        CellText("物流枢纽智慧优化调度", (300, 200, 400, 230)),
        CellText("整合不同物流枢纽的基础信息", (500, 200, 700, 230)),
        CellText("医疗健康", (100, 300, 200, 330)),
        CellText("医保基金联合监管", (300, 300, 400, 330)),
        CellText("联合医保经办等多主体", (500, 300, 700, 330)),
        CellText("45", (450, 600, 480, 630)),
    ]
    matrix = build_matrix_anchored(cells)
    joined = " ".join(" ".join(row) for row in matrix)
    assert "附件2" not in joined
    assert "45" not in joined
    assert "医保基金联合监管" in joined
