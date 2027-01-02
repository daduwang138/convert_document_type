"""P2-03 页面级无框线/三线表发现（page_tables）的回归测试。"""

from __future__ import annotations

from pathlib import Path

import pymupdf

from convert_tool.infrastructure.document_ir.model import (
    Box,
    Cell,
    CharBox,
    Evidence,
    Line,
    Region,
    RegionType,
    Source,
    Table,
)
from convert_tool.infrastructure.document_ir.page_tables import (
    MIN_TABLE_CELL_GAP,
    TABLE_CELL_GAP_RATIO,
    PageTable,
    _band_is_table,
    _candidate_bands,
    _cell_text_weight,
    _Chunk,
    _column_bands,
    _geometry_matrix,
    _is_prose_column,
    _margin_table_bands,
    _numeric_continuation_row,
    _page_chunks,
    _strict_two_column_bands,
    _table_row_like,
    detect_page_tables,
    is_diagram_like_table,
    is_formula_like_table,
    is_prose_like_table,
    is_sparse_layout_table,
    is_tick_label_band,
    refine_with_geometry,
    replace_with_page_tables,
)


def _grid_pdf(path: Path) -> None:
    document = pymupdf.open()
    page = document.new_page(width=400, height=300)
    rows = [
        ["Name", "Value", "Score"],
        ["Alpha", "0.98", "High"],
        ["Beta", "0.87", "Low"],
        ["Gamma", "0.75", "Mid"],
    ]
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            page.insert_text((40 + c * 110, 80 + r * 25), text, fontsize=10)
    document.save(path)
    document.close()


def _line(text: str, x0: float, y0: float, x1: float, y1: float) -> Region:
    chars = tuple(
        CharBox(text=ch, box=Box(x0, y0, x1, y1), origin=(x0, y1), source=Source.TEXT_LAYER)
        for ch in text
    )
    line = Line(chars=chars)
    box = Box(x0, y0, x1, y1)
    return Region(
        type=RegionType.BODY,
        box=box,
        evidence=Evidence.RULE,
        confidence=0.9,
        lines=(line,),
    )


def test_detect_page_tables_finds_borderless_grid(tmp_path: Path) -> None:
    path = tmp_path / "grid.pdf"
    _grid_pdf(path)
    document = pymupdf.open(path)
    try:
        found = detect_page_tables(document[0], 400, 300, 0)
    finally:
        document.close()
    assert len(found) == 1
    table = found[0].table
    assert (table.rows, table.cols) == (4, 3)
    texts = {cell.text for cell in table.cells}
    assert {"Name", "Value", "Score", "Alpha", "0.98", "Gamma", "Mid"} <= texts


def test_detect_page_tables_rejects_single_column_prose(tmp_path: Path) -> None:
    path = tmp_path / "prose.pdf"
    document = pymupdf.open()
    page = document.new_page(width=400, height=300)
    for index in range(6):
        page.insert_text(
            (30, 60 + index * 18),
            "This is a normal paragraph line that should never be treated as a table row.",
            fontsize=9,
        )
    document.save(path)
    document.close()
    document = pymupdf.open(path)
    try:
        assert detect_page_tables(document[0], 400, 300, 0) == []
    finally:
        document.close()


def test_detect_page_tables_respects_exclude_boxes(tmp_path: Path) -> None:
    """图内标签/已有表格区域与候选表带重叠时应跳过，避免坐标轴刻度被当成表格。"""
    path = tmp_path / "excluded.pdf"
    _grid_pdf(path)
    document = pymupdf.open(path)
    try:
        found = detect_page_tables(document[0], 400, 300, 0, exclude_boxes=[Box(30, 55, 350, 180)])
    finally:
        document.close()
    assert found == []


def test_detect_page_tables_replaces_dominated_table_fragment(tmp_path: Path) -> None:
    """已有表格区域仅覆盖表头小块时，更强的整表表带仍应被重新发现。"""
    path = tmp_path / "fragment.pdf"
    _grid_pdf(path)
    document = pymupdf.open(path)
    try:
        page = document[0]
        full = detect_page_tables(page, 400, 300, 0)
        assert len(full) == 1
        box = full[0].box
        fragment = Box(box.x0, box.y0, box.x1 - 15, box.y0 + 10)
        assert len(detect_page_tables(page, 400, 300, 0, table_boxes=[fragment])) == 1
        assert detect_page_tables(page, 400, 300, 0, table_boxes=[box]) == []
    finally:
        document.close()


def test_replace_with_page_tables_drops_dominated_existing_table() -> None:
    from convert_tool.infrastructure.document_ir.model import Provenance

    old_box = Box(100, 110, 180, 125)
    old = Table(
        rows=2,
        cols=5,
        cells=(Cell("old", 0, 0), Cell("fragment", 1, 1)),
        provenance=Provenance(
            page=0,
            box=old_box,
            source=Source.TEXT_LAYER,
            evidence=Evidence.RULE,
            confidence=0.92,
        ),
    )
    old_region = Region(
        type=RegionType.TABLE,
        box=old_box,
        evidence=Evidence.RULE,
        confidence=0.92,
        block=old,
    )
    discovered_table = Table(
        rows=4,
        cols=5,
        cells=(Cell("Name", 0, 0), Cell("Alpha", 1, 0)),
        provenance=Provenance(
            page=0,
            box=Box(40, 70, 280, 170),
            source=Source.TEXT_LAYER,
            evidence=Evidence.MODEL,
            confidence=0.9,
        ),
    )
    discovery = PageTable(table=discovered_table, box=Box(40, 70, 280, 170), score=0.9)
    first = _line("Name Value", 40, 70, 280, 85)
    result = replace_with_page_tables([old_region, first], [discovery])
    assert [region.block for region in result] == [discovered_table]
    assert result[0].type is RegionType.TABLE


def test_replace_with_page_tables_removes_table_lines_and_keeps_caption() -> None:
    caption = _line("Table 1: demo", 40, 40, 200, 55)
    first = _line("Name Value Score", 40, 70, 280, 85)
    second = _line("Alpha 0.98 High", 40, 95, 260, 110)
    from convert_tool.infrastructure.document_ir.model import Cell, Provenance

    table = Table(
        rows=2,
        cols=3,
        cells=(Cell("Name", 0, 0), Cell("Alpha", 1, 0)),
        provenance=Provenance(
            page=0,
            box=Box(40, 70, 280, 110),
            source=Source.TEXT_LAYER,
            evidence=Evidence.MODEL,
            confidence=0.9,
        ),
    )
    discovery = PageTable(table=table, box=Box(40, 70, 280, 110), score=0.9)
    result = replace_with_page_tables([caption, first, second], [discovery])
    assert len(result) == 2
    assert result[0].block is None  # 表题保留
    assert result[1].type is RegionType.TABLE
    assert result[1].block is table
    assert len(result[1].lines) == 2


def test_candidate_bands_strip_same_height_prose_column() -> None:
    """双栏论文中与右栏表格同高的左栏正文行应被剔除，不混进表带。"""
    chunks: list[_Chunk] = []
    for row_index in range(5):
        y0 = 100 + row_index * 22
        # 左栏正文：每行一条 24 字长句
        chunks.append(_Chunk("本" * 24, 20, y0, 250, y0 + 10))
        # 右栏 3 列表格：每行 3 个短单元格
        for col in range(3):
            x0 = 320 + col * 70
            chunks.append(_Chunk(f"v{row_index}{col}", x0, y0, x0 + 30, y0 + 10))
    rows = []
    for row_index in range(5):
        y = 100 + row_index * 22
        rows.append([chunk for chunk in chunks if chunk.y0 == y])
    bands = _candidate_bands(rows)
    assert len(bands) == 1
    kept = [chunk for row in bands[0] for chunk in row]
    assert all(chunk.x0 >= 300 for chunk in kept)
    assert len(kept) == 15


def _chart_pdf(path: Path) -> None:
    document = pymupdf.open()
    page = document.new_page(width=400, height=300)
    rows = [
        ["Name", "Value", "Score"],
        ["Alpha", "0.98", "High"],
        ["Beta", "0.87", "Low"],
        ["Gamma", "0.75", "Mid"],
    ]
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            page.insert_text((40 + c * 110, 80 + r * 25), text, fontsize=10)
    for index in range(10):
        page.draw_rect(
            pymupdf.Rect(42 + index * 30, 90, 52 + index * 30, 150),
            color=(0.1 + index * 0.07, 0.3, 0.7),
            fill=(0.1 + index * 0.07, 0.3, 0.7),
            width=0.5,
        )
    document.save(path)
    document.close()


def test_detect_page_tables_rejects_colored_bar_chart(tmp_path: Path) -> None:
    """多色窄条柱状图即使文本排成网格，也不能当作表格输出。"""
    path = tmp_path / "chart.pdf"
    _chart_pdf(path)
    document = pymupdf.open(path)
    try:
        assert detect_page_tables(document[0], 400, 300, 0) == []
    finally:
        document.close()


def test_raw_tables_skip_chart_graphics() -> None:
    import types

    from convert_tool.infrastructure.document_ir.assemble import _raw_tables

    class _Table:
        bbox = (0.0, 0.0, 200.0, 120.0)

        def extract(self) -> list[list[str]]:
            return [[f"c{row}{col}" for col in range(4)] for row in range(5)]

    class _Page:
        def find_tables(self) -> object:
            return types.SimpleNamespace(tables=[_Table()])

        def get_drawings(self) -> list[dict[str, object]]:
            return [
                {
                    "rect": pymupdf.Rect(10 + index * 15, 20, 20 + index * 15, 100),
                    "fill": (0.1 * index, 0.4, 0.8),
                    "color": (0.1 * index, 0.4, 0.8),
                }
                for index in range(10)
            ]

    assert _raw_tables(_Page()) == []


def test_chart_detection_accepts_fill_only_bars() -> None:
    """只填充不描边的多色柱体（matplotlib 常见）同样判为图表。"""
    from convert_tool.infrastructure.document_ir.model import Box
    from convert_tool.infrastructure.document_ir.page_tables import is_chart_like_table

    class _Page:
        def get_drawings(self) -> list[dict[str, object]]:
            return [
                {
                    "rect": pymupdf.Rect(10 + index * 15, 20, 20 + index * 15, 100),
                    "fill": (0.1 * index, 0.4, 0.8),
                    "color": None,
                }
                for index in range(10)
            ]

    assert is_chart_like_table(_Page(), Box(0.0, 0.0, 200.0, 120.0), text_units=5)


def test_chart_detection_accepts_two_color_bars_with_varying_lengths() -> None:
    """双色堆叠条形图（浅/深两系列）不应因颜色数少于 4 被漏判。"""
    from convert_tool.infrastructure.document_ir.model import Box
    from convert_tool.infrastructure.document_ir.page_tables import is_chart_like_table

    class _Page:
        def get_drawings(self) -> list[dict[str, object]]:
            widths = [5, 8, 10, 12, 15, 18, 20, 22, 25, 28]
            return [
                {
                    "rect": pymupdf.Rect(10, 10 + index * 10, 10 + width, 17 + index * 10),
                    "fill": (0.53, 0.71, 0.94) if index % 2 else (0.05, 0.25, 0.45),
                    "color": None,
                }
                for index, width in enumerate(widths)
            ]

    assert is_chart_like_table(_Page(), Box(0.0, 0.0, 200.0, 120.0), text_units=5)


def test_two_color_grid_shading_is_not_chart() -> None:
    """灰度斑马纹表格底纹即使列宽不同，也不应被当作双色条形图。"""
    from convert_tool.infrastructure.document_ir.model import Box
    from convert_tool.infrastructure.document_ir.page_tables import is_chart_like_table

    class _Page:
        def get_drawings(self) -> list[dict[str, object]]:
            widths = [24.5, 23.7, 35.2, 28.4, 29.1, 28.1]
            return [
                {
                    "rect": pymupdf.Rect(
                        10 + index * 30,
                        10 + index * 20,
                        10 + index * 30 + width,
                        25 + index * 20,
                    ),
                    "fill": (0.96, 0.96, 0.95) if index % 2 else (0.92, 0.93, 0.93),
                    "color": None,
                }
                for index, width in enumerate(widths)
            ]

    assert not is_chart_like_table(_Page(), Box(0.0, 0.0, 300.0, 180.0), text_units=5)


def test_table_shading_is_not_chart() -> None:
    """整行整列的表格底纹（宽矩形）不是图表柱体。"""
    from convert_tool.infrastructure.document_ir.model import Box
    from convert_tool.infrastructure.document_ir.page_tables import is_chart_like_table

    class _Page:
        def get_drawings(self) -> list[dict[str, object]]:
            return [
                {
                    "rect": pymupdf.Rect(0, 10 + index * 20, 200, 25 + index * 20),
                    "fill": (0.9, 0.9 - index * 0.05, 0.8),
                    "color": None,
                }
                for index in range(10)
            ]

    assert not is_chart_like_table(_Page(), Box(0.0, 0.0, 200.0, 220.0), text_units=5)


def test_dense_continuous_colormap_heatmap_is_chart_not_table() -> None:
    """大文字密度热力图（连续色阶矩形网格）应判为图内假表。"""
    from convert_tool.infrastructure.document_ir.model import Box
    from convert_tool.infrastructure.document_ir.page_tables import is_chart_like_table

    class _Page:
        def get_drawings(self) -> list[dict[str, object]]:
            return [
                {
                    "rect": pymupdf.Rect(
                        10 + (i % 10) * 12,
                        10 + (i // 10) * 8,
                        21 + (i % 10) * 12,
                        17 + (i // 10) * 8,
                    ),
                    "fill": ((i % 10) / 10.0, 0.3, (i // 10) / 10.0),
                    "color": None,
                }
                for i in range(100)
            ]

    assert is_chart_like_table(_Page(), Box(0.0, 0.0, 200.0, 120.0), text_units=120)


def test_dense_discrete_shaded_table_is_not_chart() -> None:
    """大文字密度但只有少量离散底纹色的真实数据表应保留。"""
    from convert_tool.infrastructure.document_ir.model import Box
    from convert_tool.infrastructure.document_ir.page_tables import is_chart_like_table

    class _Page:
        def get_drawings(self) -> list[dict[str, object]]:
            palette = [(0.9, 0.95, 1.0), (0.8, 0.9, 1.0), (0.7, 0.85, 1.0)]
            return [
                {
                    "rect": pymupdf.Rect(
                        10 + (i % 10) * 18,
                        10 + (i // 10) * 8,
                        25 + (i % 10) * 18,
                        17 + (i // 10) * 8,
                    ),
                    "fill": palette[i % len(palette)],
                    "color": None,
                }
                for i in range(100)
            ]

    assert not is_chart_like_table(_Page(), Box(0.0, 0.0, 200.0, 120.0), text_units=120)


def test_dense_conditional_format_table_with_dozens_of_colors_is_not_chart() -> None:
    """条件格式彩色结果表（约 40 色离散分档）不是连续色阶热力图，应保留。"""
    from convert_tool.infrastructure.document_ir.model import Box
    from convert_tool.infrastructure.document_ir.page_tables import is_chart_like_table

    class _Page:
        def get_drawings(self) -> list[dict[str, object]]:
            return [
                {
                    "rect": pymupdf.Rect(
                        10 + (i % 10) * 18,
                        10 + (i // 10) * 8,
                        25 + (i % 10) * 18,
                        17 + (i // 10) * 8,
                    ),
                    "fill": ((i % 40) / 40.0, 0.4, 1.0 - (i % 40) / 40.0),
                    "color": None,
                }
                for i in range(100)
            ]

    assert not is_chart_like_table(_Page(), Box(0.0, 0.0, 200.0, 120.0), text_units=120)


def test_table_exclude_boxes_include_captions_and_figures() -> None:
    """图注/图内文字不能在页面级表格发现中再次被当作表格输入结构模型。"""
    from convert_tool.infrastructure.document_ir.assemble import _table_exclude_boxes

    regions = [
        Region(
            type=RegionType.CAPTION,
            box=Box(10, 20, 300, 50),
            evidence=Evidence.RULE,
            confidence=0.86,
        ),
        Region(
            type=RegionType.FIGURE,
            box=Box(0, 60, 320, 200),
            evidence=Evidence.RULE,
            confidence=0.9,
        ),
        Region(
            type=RegionType.TABLE,
            box=Box(30, 210, 350, 280),
            evidence=Evidence.RULE,
            confidence=0.9,
            block=Table(
                rows=1,
                cols=1,
                cells=(Cell("指标", 0, 0),),
                provenance=None,  # type: ignore[arg-type]
            ),
        ),
        Region(
            type=RegionType.TABLE,
            box=Box(30, 290, 350, 340),
            evidence=Evidence.RULE,
            confidence=0.9,
        ),
    ]
    boxes = _table_exclude_boxes(regions)
    assert [box.y0 for box in boxes] == [20, 60, 210]


def test_drop_figure_internal_tables_removes_legend_but_keeps_edge_table() -> None:
    """与 FIGURE 大面积重叠的表检测框（散点图图例）应删除，边缘表保持。"""
    from convert_tool.infrastructure.document_ir.assemble import _drop_figure_internal_tables

    regions = [
        Region(
            type=RegionType.FIGURE,
            box=Box(0, 0, 300, 300),
            evidence=Evidence.RULE,
            confidence=0.9,
        ),
        Region(
            type=RegionType.TABLE,
            box=Box(50, 50, 150, 150),
            evidence=Evidence.RULE,
            confidence=0.9,
        ),
        Region(
            type=RegionType.TABLE,
            box=Box(250, 50, 400, 150),
            evidence=Evidence.RULE,
            confidence=0.9,
        ),
        Region(
            type=RegionType.TABLE,
            box=Box(110, 110, 260, 260),
            evidence=Evidence.RULE,
            confidence=0.9,
        ),
    ]
    kept = _drop_figure_internal_tables(regions)
    tables = [region for region in kept if region.type is RegionType.TABLE]
    assert {box.box.x0 for box in tables} == {110, 250}


def test_numeric_cells_weight_does_not_reject_tight_numeric_table() -> None:
    """紧密数字列合并后的块仍应算数值单元格，不能按长句正文拒绝。"""
    assert _cell_text_weight("460 (31.20) 38 (2) 13,278") == 0
    numeric_row = [
        _Chunk("p = 15 BFGS", 10, 20, 80, 30),
        _Chunk("BFGS", 85, 20, 105, 30),
        _Chunk("374 (28.80) 33 (3) 10,904", 110, 20, 240, 30),
        _Chunk("16.10 (0.65)", 250, 20, 300, 30),
        _Chunk("80.10 (11.50)", 310, 20, 360, 30),
    ]
    prose_row = [
        _Chunk("This is a long sentence in body text", 10, 40, 220, 50),
        _Chunk("that should not become a table row", 230, 40, 420, 50),
    ]
    assert _table_row_like(numeric_row)
    assert _numeric_continuation_row(
        [
            _Chunk("p = 15 BFGS", 10, 20, 80, 30),
            _Chunk("374 (28.80) 33 (3) 10,904", 90, 20, 220, 30),
            _Chunk("16.10 (0.65) 80.10 (11.50)", 230, 20, 360, 30),
        ]
    )
    assert not _numeric_continuation_row(prose_row)
    assert not _table_row_like(prose_row)
    band = [
        [
            _Chunk("p 3 BFGS", 10, 20 + i * 12, 80, 30 + i * 12),
            _Chunk("147 (3.94) 12 (1) 4,181", 90, 20 + i * 12, 220, 30 + i * 12),
            _Chunk("5.29 (0.53) 68.90 (20.70)", 230, 20 + i * 12, 360, 30 + i * 12),
        ]
        for i in range(4)
    ]
    assert _band_is_table(band)


def test_candidate_bands_absorb_multilevel_header_row() -> None:
    """表带内介于两级表头之间的 Full/Fold mean 行应被吸收，不截断表带。"""

    def row(index: int, texts: list[str]) -> list[_Chunk]:
        return [
            _Chunk(text, 10 + i * 100, 20 + index * 12, 80 + i * 100, 30 + index * 12)
            for i, text in enumerate(texts)
        ]

    rows = [
        row(0, ["α=1", "α=1.5", "α=2"]),
        row(1, ["Full Fold mean Fold sd"] * 3),
        row(2, ["-0.1284", "0.0008", "32"]),
        row(3, ["-0.5587", "0.0119", "28"]),
        row(4, ["-0.5466", "0.0193", "25"]),
        row(5, ["-0.7563", "0.0078", "31"]),
    ]
    bands = _candidate_bands(rows)
    assert len(bands) == 1
    assert len(bands[0]) == 6


def test_refined_table_chunks_split_tight_numeric_columns(tmp_path: Path) -> None:
    """表格专用紧间距切分：列间小留白应拆开，同格数字与括号仍留在一块。"""
    path = tmp_path / "tight.pdf"
    document = pymupdf.open()
    page = document.new_page(width=400, height=300)
    for row in range(4):
        page.insert_text((40, 80 + row * 25), "165 (11.10)   16 (2)   350 (18)", fontsize=10)
    document.save(path)
    document.close()
    document = pymupdf.open(path)
    try:
        default_rows = [c.text for c in _page_chunks(document[0])]
        refined_rows = [
            c.text
            for c in _page_chunks(
                document[0],
                gap_ratio=TABLE_CELL_GAP_RATIO,
                min_gap=MIN_TABLE_CELL_GAP,
            )
        ]
    finally:
        document.close()
    assert default_rows == ["165 (11.10) 16 (2) 350 (18)"] * 4
    assert refined_rows == ["165 (11.10)", "16 (2)", "350 (18)"] * 4


def test_band_accepts_long_event_labels_but_rejects_long_prose() -> None:
    """大表的事件名整列长标签可成表；小表同类长标签与正文碎片仍拒。"""

    def row(index: int, texts: list[str]) -> list[_Chunk]:
        return [
            _Chunk(text, 10 + i * 160, 20 + index * 12, 150 + i * 160, 30 + index * 12)
            for i, text in enumerate(texts)
        ]

    def events(count: int) -> list[list[_Chunk]]:
        return [
            row(
                i,
                [
                    "Li Qiang’s election as Chinese premier (2023)",
                    str(i + 1),
                    str(i + 2),
                    "World Humanoid Robot Games (2025)",
                    str(i + 4),
                    str(i + 5),
                ],
            )
            for i in range(count)
        ]

    prose = [
        row(
            i,
            [
                "This is a full sentence that belongs to a body paragraph",
                "and another full sentence that should never become a table",
                "a third full sentence that must be rejected as prose",
                "and the last full sentence for a four column pseudo table",
            ],
        )
        for i in range(14)
    ]
    assert _band_is_table(events(14))
    assert not _band_is_table(events(6))
    assert not _band_is_table(prose)
    # 大表表头紧排时多列名会被整页阈值并成 51 字长块；放宽档接受，小表仍拒。
    merged_header = row(
        0,
        [
            "Atomic-Seen Composite-Seen Composite-Unseen Overall",
            "Type",
            "15.70",
            "0.20",
            "1.30",
            "6.10",
        ],
    )
    assert _band_is_table([merged_header, *events(13)])
    assert not _band_is_table([merged_header, *events(5)])


def test_refine_with_geometry_restores_packed_columns(tmp_path: Path) -> None:
    path = tmp_path / "packed.pdf"
    document = pymupdf.open()
    page = document.new_page(width=400, height=300)
    for row in range(4):
        for col, text in enumerate(("Alpha", "0.98", "High", "ok")):
            page.insert_text((40 + col * 75, 80 + row * 25), text, fontsize=10)
    document.save(path)
    document.close()
    document = pymupdf.open(path)
    try:
        box = Box(0, 0, 400, 300)
        packed = Table(
            rows=4,
            cols=2,
            cells=(Cell(text="Alpha 0.98", row=0, col=0, row_span=1, col_span=1),),
            column_widths=(150.0, 50.0),
            row_heights=(20.0, 20.0, 20.0, 20.0),
            provenance=Evidence.RULE,
        )
        refined = refine_with_geometry(document[0], packed, box)
    finally:
        document.close()
    assert (refined.rows, refined.cols) == (4, 4)
    assert {cell.text for cell in refined.cells} >= {"Alpha", "0.98", "High", "ok"}


def test_refine_with_geometry_requires_same_row_count(tmp_path: Path) -> None:
    path = tmp_path / "rowshift.pdf"
    _grid_pdf(path)
    document = pymupdf.open(path)
    try:
        box = Box(0, 0, 400, 300)
        shifted = Table(
            rows=3,
            cols=2,
            cells=(Cell(text="Name Value", row=0, col=0, row_span=1, col_span=1),),
            column_widths=(150.0, 50.0),
            row_heights=(20.0, 20.0, 20.0),
            provenance=Evidence.RULE,
        )
        refined = refine_with_geometry(document[0], shifted, box)
    finally:
        document.close()
    assert refined is shifted


def test_refine_with_geometry_merges_inflated_full_width_rows(tmp_path: Path) -> None:
    path = tmp_path / "inflated.pdf"
    _grid_pdf(path)
    document = pymupdf.open(path)
    try:
        box = Box(0, 0, 400, 300)
        inflated = Table(
            rows=7,
            cols=3,
            cells=(
                Cell(text="Name Value Score", row=1, col=0, row_span=1, col_span=3),
                Cell(text="Alpha 0.98 High", row=3, col=0, row_span=1, col_span=3),
                Cell(text="Beta 0.87 Low", row=5, col=0, row_span=1, col_span=3),
            ),
            column_widths=(100.0, 100.0, 100.0),
            row_heights=(20.0,) * 7,
            provenance=Evidence.RULE,
        )
        refined = refine_with_geometry(document[0], inflated, box)
    finally:
        document.close()
    assert (refined.rows, refined.cols) == (4, 3)
    assert {cell.text for cell in refined.cells} >= {"Name", "Value", "Score", "Alpha", "Gamma"}


def test_refine_with_geometry_recovers_missing_tail_row(tmp_path: Path) -> None:
    path = tmp_path / "missing-tail.pdf"
    document = pymupdf.open()
    page = document.new_page(width=400, height=300)
    for row in range(4):
        for col, text in enumerate(("Alpha", "0.98", "High", "ok", "7")):
            page.insert_text((30 + col * 68, 80 + row * 25), text, fontsize=10)
    document.save(path)
    document.close()
    document = pymupdf.open(path)
    try:
        box = Box(0, 0, 400, 300)
        short = Table(
            rows=3,
            cols=4,
            cells=(Cell(text="Alpha 0.98 High ok 7", row=0, col=0, row_span=1, col_span=4),),
            column_widths=(80.0, 60.0, 50.0, 40.0),
            row_heights=(20.0, 20.0, 20.0),
            provenance=Evidence.MODEL,
        )
        refined = refine_with_geometry(document[0], short, box)
    finally:
        document.close()
    assert (refined.rows, refined.cols) == (4, 5)
    assert {cell.text for cell in refined.cells} >= {"Alpha", "0.98", "High", "ok", "7"}


def test_geometry_matrix_retries_with_tighter_column_gap() -> None:
    """列缝落在默认阈值边界内时，几何投影用更紧列缝重试恢复多列。"""
    chunks = [
        _Chunk(text, x, row * 20.0, x + 20.0, row * 20.0 + 10.0)
        for row in range(4)
        for x, text in ((0.0, "n"), (25.2, "r"), (50.4, "MSE"))
    ]
    matrix = _geometry_matrix(chunks)
    assert len(matrix) == 4
    assert len(matrix[0]) == 3
    assert matrix[0] == ["n", "r", "MSE"]


def test_three_long_chunks_are_recognized_as_sidebar() -> None:
    prose = [
        _Chunk("This is a long sentence from the left column.", 10, 10, 150, 20),
        _Chunk("Another full sentence that must not join the table.", 10, 30, 150, 40),
        _Chunk("A third long sentence continues in the sidebar.", 10, 50, 150, 60),
    ]
    assert _is_prose_column(prose)
    assert not _is_prose_column(prose[:2])
    assert not _is_prose_column(
        [
            _Chunk("Model", 10, 10, 30, 20),
            _Chunk("DeepSeek LLM 7B Chat Stage1", 10, 30, 130, 40),
            _Chunk("DeepSeek LLM 7B Chat Stage2", 10, 50, 130, 60),
        ]
    )
    # 正文被表格行切成“两条句子 + 一个短词”时仍应识别为正文栏。
    assert _is_prose_column(
        [
            _Chunk("and 0.174 ms in MuJoCo C 3.14.", 49, 10, 185, 18),
            _Chunk("C. Thin-Plate Stacking with CUDA SDF-DCD and Adapted", 49, 30, 300, 38),
            _Chunk("DAT", 49, 50, 67, 58),
        ]
    )


def test_small_right_table_keeps_after_stripping_fragmented_left_prose() -> None:
    """左栏正文碎成三块时，右栏 3 行小表仍应成带并剔除左栏正文。"""

    def table_row(y: float, texts: list[str]) -> list[_Chunk]:
        return [
            _Chunk(text, 312 + index * 48, y, 312 + index * 48 + 42, y + 8)
            for index, text in enumerate(texts)
        ]

    rows = [
        table_row(20, ["Training physics", "Loop (s)", "CPU error", "Warp error", "Falls"])
        + [_Chunk("and 0.174 ms in MuJoCo C 3.14.", 49, 20, 185, 28)],
        table_row(32, ["Physics curriculum", "155.38", "0.0185", "0.1010", "8"])
        + [_Chunk("C. Thin-Plate Stacking with CUDA SDF-DCD and Adapted", 49, 32, 300, 40)],
        table_row(44, ["Soles + primal Newton throughout", "240.48", "0.0234", "0.0923", "10"])
        + [_Chunk("DAT", 49, 44, 67, 52)],
    ]
    bands = _candidate_bands(rows)
    assert len(bands) == 1
    texts = [cell.text for band in bands for line in band for cell in line]
    assert "Training physics" in texts and "Soles + primal Newton throughout" in texts
    assert not any("MuJoCo" in text or "Thin-Plate" in text for text in texts)


def test_candidate_band_skips_other_column_prose_row() -> None:
    """右栏表格跨过左栏正文行时，正文不打断表带，也不混入表格。"""

    def row(y: float, texts: list[str], x0: float) -> list[_Chunk]:
        return [
            _Chunk(text, x0 + i * 24, y, x0 + i * 24 + 20, y + 8) for i, text in enumerate(texts)
        ]

    rows = [
        row(10, ["Method", "PC", "SA"], 200),
        row(22, ["long sentence in left column that spans full line width"], 10),
        row(30, ["Ours", "1.0", "2.0"], 200),
        row(40, ["Base", "3.0", "4.0"], 200),
        row(50, ["Tuned", "5.0", "6.0"], 200),
    ]
    bands = _candidate_bands(rows)
    assert len(bands) == 1
    texts = [cell.text for band in bands for line in band for cell in line]
    assert "Method" in texts and "Tuned" in texts
    assert not any("long sentence" in text for text in texts)


def test_candidate_band_accepts_textual_numeric_table_with_group_labels() -> None:
    """人名+短数值列的三列表应整表成带，不把姓名列当正文剔除，并吸收分组标签行。"""
    rows: list[list[_Chunk]] = []
    y = 100.0
    for texts in (
        ["Player 1", "Player 2", "p-value"],
        ["Same position"],
        ["Damian Lillard (PG)a", "Ben Simmons (PG)d", "0.002"],
        ["Victor Oladipo (SG)c", "Lance Stephenson (SG)", "0.774"],
        ["LeBron James (SF)a", "Paul George (SF)b", "0.002"],
        ["Different positions"],
        ["Chris Paul (PG)", "Serge Ibaka (PF)", "0.138"],
        ["Courtney Lee (SG)", "Otto Porter Jr. (SF)", "0.300"],
        ["LeBron James (SF)", "Stephen Curry (PG)", "0.002"],
    ):
        xs = [185.0, 287.0, 399.0]
        rows.append([_Chunk(text, xs[i], y, xs[i] + 70, y + 9) for i, text in enumerate(texts)])
        y += 12.0
    bands = _candidate_bands(rows)
    assert len(bands) == 1
    assert len(bands[0]) == 9
    texts = [cell.text for line in bands[0] for cell in line]
    assert "Player 1" in texts and "Different positions" in texts and "0.774" in texts


def test_band_rejects_bibliography_word_fragments() -> None:
    """参考文献被拆成逐词块时（大量 X., / 姓, 与 URL）不应判表格。"""
    rows = [
        ["Tarquini,", "S.,", "Isola,", "I.,", "Favalli,", "M.,"],
        ["Dotta,", "G.,", "2023.", "TINITALY,", "a", "digital"],
        ["model", "of", "Italy", "with", "a", "ver-"],
        ["sion", "1.1.", "URL:", "https://tinitaly.pi.ingv.it/,"],
    ]
    band = [
        [
            _Chunk(text, 40 + i * 40, 80 + r * 12, 40 + i * 40 + 35, 90 + r * 12)
            for i, text in enumerate(row)
        ]
        for r, row in enumerate(rows)
    ]
    assert not _band_is_table(band)


def test_strict_two_column_bands_split_clean_gutter_and_protect_wide_table() -> None:
    """通页栏缝且两侧均为正文时按栏检测；通栏表格缺少正文特征时保持整页。"""
    chunks: list[_Chunk] = []
    long_text = "这是一段长度足够的双栏正文用于证明分栏布局存在并且可读"
    for i in range(12):
        y = 60 + i * 16
        chunks.append(_Chunk(long_text, 20, y, 280, y + 10))
        chunks.append(_Chunk(long_text, 320, y, 580, y + 10))
    # 右栏下方放一张 3×3 小表，左栏同时也有正文。
    for r in range(3):
        y = 260 + r * 15
        for c, text in enumerate(("模型", "12.3", "45.6")):
            x = 320 + c * 85
            chunks.append(_Chunk(text, x, y, x + 70, y + 10))
    bands = _strict_two_column_bands(chunks, 600, 500)
    assert len(bands) == 1
    assert any(cell.text == "模型" for row in bands[0] for cell in row)

    # 只有一张跨越左右两半的宽表，没有成段正文：不能启用分栏。
    wide_table: list[_Chunk] = []
    for r in range(4):
        y = 100 + r * 18
        for c, text in enumerate(("A", "1", "B", "2", "C", "3")):
            x = 20 + c * 90
            wide_table.append(_Chunk(text, x, y, x + 80, y + 10))
    assert _strict_two_column_bands(wide_table, 600, 500) == []


def test_margin_table_bands_detect_side_parameter_table_next_to_body() -> None:
    """主文本栏右侧同高的窄参数表需要单独成带；缺少正文时不得误造表。"""
    chunks: list[_Chunk] = []
    long_text = "这是一段长度足够的正文用于说明右侧窄边栏参数表与主文本同高"
    for i in range(6):
        y = 100 + i * 20
        chunks.append(_Chunk(long_text, 40, y, 300, y + 12))
    for r, (name, value) in enumerate(
        (("n_layers", "32"), ("dim", "4096"), ("head_dim", "128"), ("n_heads", "32"))
    ):
        y = 100 + r * 20
        chunks.append(_Chunk(name, 430, y, 500, y + 12))
        chunks.append(_Chunk(value, 510, y, 540, y + 12))
    bands = _margin_table_bands(chunks, 600, 800)
    assert len(bands) == 1
    assert len(bands[0]) == 4
    assert any(c.text == "n_layers" for row in bands[0] for c in row)

    table_only = [c for c in chunks if c.x0 >= 430]
    assert _margin_table_bands(table_only, 600, 800) == []


def test_refine_with_geometry_adds_single_column_for_wide_table(tmp_path: Path) -> None:
    path = tmp_path / "onecol.pdf"
    document = pymupdf.open()
    page = document.new_page(width=400, height=300)
    for row in range(4):
        for col, text in enumerate(("Alpha", "0.98", "High", "ok", "7")):
            page.insert_text((30 + col * 68, 80 + row * 25), text, fontsize=10)
    document.save(path)
    document.close()
    document = pymupdf.open(path)
    try:
        box = Box(0, 0, 400, 300)
        packed = Table(
            rows=4,
            cols=4,
            cells=(Cell(text="Alpha 0.98", row=0, col=0, row_span=1, col_span=1),),
            column_widths=(80.0, 60.0, 50.0, 40.0),
            row_heights=(20.0, 20.0, 20.0, 20.0),
            provenance=Evidence.RULE,
        )
        refined = refine_with_geometry(document[0], packed, box)
    finally:
        document.close()
    assert (refined.rows, refined.cols) == (4, 5)
    assert {cell.text for cell in refined.cells} >= {"Alpha", "0.98", "High", "ok", "7"}


def _side_by_side_chunks(left_rows: int, right_rows: int, right_y0: float = 90.0) -> list[_Chunk]:
    chunks: list[_Chunk] = []
    for row in range(left_rows):
        y = 80.0 + row * 20
        for col, text in enumerate(("Method", "0.98", "High")):
            x = 40.0 + col * 55
            chunks.append(_Chunk(text, x, y, x + 45, y + 10))
    for row in range(right_rows):
        y = right_y0 + row * 20
        for col, text in enumerate(("Model", "0.87", "Low")):
            x = 250.0 + col * 45
            chunks.append(_Chunk(text, x, y, x + 38, y + 10))
    return chunks


def test_column_bands_retrieves_overlapping_side_by_side_tables() -> None:
    bands = _column_bands(_side_by_side_chunks(4, 4), 420.0, 400.0)
    assert len(bands) == 2
    assert {len(band) for band in bands} == {4}
    xs = [min(c.x0 for row in band for c in row) for band in bands]
    assert xs == [40.0, 250.0]


def test_column_bands_requires_four_rows_on_both_sides() -> None:
    """单侧仅 3 行时可能是图表刻度/表头碎片，不启用并排分栏重试。"""
    assert _column_bands(_side_by_side_chunks(3, 4), 420.0, 400.0) == []
    assert _column_bands(_side_by_side_chunks(4, 3), 420.0, 400.0) == []


def test_column_bands_requires_vertical_overlap() -> None:
    assert _column_bands(_side_by_side_chunks(4, 4, right_y0=220.0), 420.0, 400.0) == []


def test_band_rejects_formula_fragments_but_keeps_numeric_error_cells() -> None:
    """公式碎片（=、−、∑ 配字母）成带应拒绝；数值 ± 误差列不是公式。"""
    from convert_tool.infrastructure.document_ir.page_tables import _is_formula_cell

    def row(index: int, texts: list[str]) -> list[_Chunk]:
        return [
            _Chunk(text, 10 + col * 90, 20 + index * 14, 80 + col * 90, 32 + index * 14)
            for col, text in enumerate(texts)
        ]

    formula_band = [
        row(0, ["α ± β", "θ − φ", "αk > 0"]),
        row(1, ["Name", "Value", "Score"]),
        row(2, ["Alpha", "1.2", "3.4"]),
    ]
    numeric_band = [
        row(0, ["Name", "Mean ± SD", "Score"]),
        row(1, ["Alpha", "0.98 ± 0.02", "1.2"]),
        row(2, ["Beta", "0.87 ± 0.03", "3.4"]),
    ]
    assert _is_formula_cell("α ± β")
    assert _is_formula_cell("θ − φ")
    assert not _is_formula_cell("0.98 ± 0.02")
    assert not _is_formula_cell("PTv3 9,036 ↑34.1×")
    assert not _band_is_table(formula_band)
    assert _band_is_table(numeric_band)


def test_prose_like_table_rejects_multicolumn_news_text() -> None:
    prose = "一季度工业增加值同比增长，制造业投资保持较快增长。"
    prose_cells = tuple(
        Cell(text=prose, row=index // 3, col=index % 3, row_span=1, col_span=1)
        for index in range(6)
    )
    news_table = Table(
        rows=3,
        cols=6,
        cells=prose_cells,
        provenance=Evidence.RULE,
    )
    numeric = Table(
        rows=3,
        cols=6,
        cells=(
            Cell(text="指标", row=0, col=0, row_span=1, col_span=1),
            Cell(text="产量", row=0, col=1, row_span=1, col_span=1),
            Cell(text="48.5", row=1, col=0, row_span=1, col_span=1),
            Cell(text="增长 1.4%", row=1, col=1, row_span=1, col_span=1),
        ),
        provenance=Evidence.RULE,
    )
    assert is_prose_like_table(news_table)
    assert not is_prose_like_table(numeric)


def test_tick_label_band_is_rejected_and_numeric_table_kept() -> None:
    from convert_tool.infrastructure.document_ir.model import Box

    class _ChartPage:
        def get_drawings(self) -> list[dict[str, object]]:
            return [
                {
                    "rect": pymupdf.Rect(10 + i, 10, 80 + i, 80),
                    "items": [("l", pymupdf.Point(10 + i, 10), pymupdf.Point(40 + i, 70))],
                }
                for i in range(45)
            ]

    box = Box(10.0, 100.0, 310.0, 130.0)
    tick_texts = ["2", "4", "6", "8", "10", "12", "polynomial degree", "(a)"]
    assert is_tick_label_band(_ChartPage(), box, tick_texts, row_count=2)
    decimal_table = [
        "AmazonBooks",
        "27.1",
        "31.0",
        "46.4",
        "29.3",
        "DEEP100M",
        "60.3",
        "68.1",
        "model selection",
        "0.4",
        "0.5",
    ]
    assert not is_tick_label_band(_ChartPage(), box, decimal_table, row_count=2)

    class _TablePage:
        def get_drawings(self) -> list[dict[str, object]]:
            return []

    assert not is_tick_label_band(_TablePage(), box, tick_texts, row_count=2)


def test_sparse_layout_table_rejected_but_dense_table_kept() -> None:
    sparse = Table(
        rows=8,
        cols=29,
        cells=tuple(
            Cell(text=f"标签{index}", row=1 + index % 4, col=2 + index, row_span=1, col_span=1)
            for index in range(8)
        ),
        provenance=Evidence.RULE,
    )
    dense = Table(
        rows=8,
        cols=12,
        cells=tuple(
            Cell(text=f"值{index}", row=index // 12, col=index % 12, row_span=1, col_span=1)
            for index in range(96)
        ),
        provenance=Evidence.RULE,
    )
    assert is_sparse_layout_table(sparse)
    assert not is_sparse_layout_table(dense)


def test_diagram_like_table_rejected_but_regular_long_description_kept() -> None:
    long_diagram = (
        "CORD local-key WRITE WQE src mem-id lkey QP sig mem-id sig lkey lkey src offset "
        "rkey dst offset remote-key size rkey sig rkey FAA WQE id x8 sig value"
    )
    diagram = Table(
        rows=6,
        cols=4,
        cells=tuple(
            [Cell(long_diagram, row=0, col=0, row_span=1, col_span=1)]
            + [
                Cell(text, row=1 + idx // 3, col=idx % 3, row_span=1, col_span=1)
                for idx, text in enumerate(("lkey", "rkey", "srcoffset", "dstoffset", "QP", "FAAWQE", "sigvalue"))
            ]
        ),
        provenance=Evidence.RULE,
    )
    regular = Table(
        rows=4,
        cols=3,
        cells=tuple(
            Cell(text, row=idx // 3, col=idx % 3, row_span=1, col_span=1)
            for idx, text in enumerate(("Name", "Value", "Note", "Alpha", "0.9", "OK", "Beta", "0.8", "OK", "Gamma", "0.7", "OK"))
        ),
        provenance=Evidence.RULE,
    )
    assert is_diagram_like_table(diagram)
    assert not is_diagram_like_table(regular)


def test_formula_like_table_detects_equation_array() -> None:
    formula = Table(
        rows=2,
        cols=2,
        cells=(
            Cell("= MSE[x]", 0, 0),
            Cell("α + β", 0, 1),
            Cell("∑ x_i", 1, 0),
            Cell("ok", 1, 1),
        ),
        provenance=Evidence.MODEL,
    )
    numeric = Table(
        rows=2,
        cols=2,
        cells=(Cell("Name", 0, 0), Cell("Value", 0, 1), Cell("Alpha", 1, 0), Cell("0.98", 1, 1)),
        provenance=Evidence.MODEL,
    )
    assert is_formula_like_table(formula)
    assert not is_formula_like_table(numeric)


def test_two_column_label_value_sectioned_table_is_detected() -> None:
    """两列 label/value 分节参数表：长模型名和跨列小节标题不应把表带切碎。"""
    rows: list[list[_Chunk]] = [
        [_Chunk("General Setup", 100, 10, 160, 20)],
        [
            _Chunk("Input Text Prompt Data", 40, 24, 90, 34),
            _Chunk("VidProM [21]", 100, 24, 170, 34),
        ],
        [
            _Chunk("Model", 50, 36, 90, 46),
            _Chunk("Wan-AI/Wan2.1-T2V-1.3B-Diffusers", 100, 36, 230, 46),
        ],
        [
            _Chunk("GPUs", 60, 48, 90, 58),
            _Chunk("2 NVIDIA H200 GPUs", 100, 48, 170, 58),
        ],
        [_Chunk("Sampling & RL Parameters", 80, 66, 190, 76)],
        [_Chunk("Group Size", 55, 80, 90, 90), _Chunk("12", 100, 80, 110, 90)],
        [_Chunk("Inference Steps", 48, 92, 90, 102), _Chunk("10", 100, 92, 110, 102)],
    ]
    bands = _candidate_bands(rows)
    assert len(bands) == 1
    texts = {chunk.text for row in bands[0] for chunk in row}
    assert {"General Setup", "Wan-AI/Wan2.1-T2V-1.3B-Diffusers", "Sampling & RL Parameters"} <= texts


def test_replace_with_page_tables_splits_superseded_stacked_table() -> None:
    """旧表区域吞并两张纵向堆叠小表时，应被两个候选拆分且保留题注正文。"""
    from convert_tool.infrastructure.document_ir.model import Provenance

    box = Box(20, 20, 220, 220)
    old_table = Table(
        rows=4,
        cols=1,
        cells=tuple(Cell(f"old{index}", index, 0) for index in range(4)),
        provenance=Provenance(
            page=0, box=box, source=Source.TEXT_LAYER, evidence=Evidence.RULE, confidence=0.8
        ),
    )
    old_lines = tuple(_line("old", 20, 30 + index * 50, 200, 40 + index * 50).lines[0] for index in range(4))
    old_region = Region(
        type=RegionType.TABLE,
        box=box,
        evidence=Evidence.RULE,
        confidence=0.8,
        block=old_table,
        lines=old_lines,
    )
    boxes = [Box(20, 20, 220, 80), Box(20, 160, 220, 220)]
    discoveries = []
    for index, table_box in enumerate(boxes):
        cells = (Cell(f"a{index}", 0, 0), Cell(f"b{index}", 0, 1))
        table = Table(
            rows=1,
            cols=2,
            cells=cells,
            provenance=Provenance(
                page=0,
                box=table_box,
                source=Source.TEXT_LAYER,
                evidence=Evidence.MODEL,
                confidence=0.9,
            ),
        )
        discoveries.append(PageTable(table=table, box=table_box, score=0.9))
    result = replace_with_page_tables([old_region], discoveries)
    assert [region.type for region in result].count(RegionType.TABLE) == 2
    body = [region for region in result if region.type is RegionType.BODY]
    assert len(body) == 1
    assert "old" in " ".join(line.text for line in body[0].lines)


def test_normalize_cell_unifies_dash_and_minus_variants() -> None:
    from tools.structure_sources import normalize_cell

    assert normalize_cell("\u22120.1284") == normalize_cell("-0.1284")
    assert normalize_cell("A\u2013B") == normalize_cell("A-B")
    assert normalize_cell("−log10 p") == normalize_cell("-log10 p")


def test_candidate_replace_requires_substantial_area_margin() -> None:
    from convert_tool.infrastructure.document_ir.page_tables import _candidate_can_replace_table

    old = Box(0, 0, 100, 100)
    # 只高出约 15% 的候选不应视为可替换旧表，避免重叠产生重复表格。
    assert not _candidate_can_replace_table(Box(0, -5, 100, 110), old)
    # 宽度显著超过旧表也拒绝。
    assert not _candidate_can_replace_table(Box(-60, -50, 160, 150), old)
    # 明显覆盖旧表且宽度接近（如分节参数表补全）才允许。
    assert _candidate_can_replace_table(Box(0, -30, 100, 130), old)


def test_sectioned_label_value_row_rejects_plain_english_phrase() -> None:
    from convert_tool.infrastructure.document_ir.page_tables import _sectioned_label_value_row

    assert _sectioned_label_value_row(
        [_Chunk("Input Text Prompt Data", 40, 0, 120, 10), _Chunk("VidProM [21]", 150, 0, 220, 10)]
    )
    assert not _sectioned_label_value_row(
        [_Chunk("Question policy", 40, 0, 150, 10), _Chunk("Reward signal", 180, 0, 300, 10)]
    )
