"""可复现评测样本（全部离线，运行时不联网）。

`real_world/pdflatex-image.pdf` 取自公开测试集 py-pdf/sample-files 的
`003-pdflatex-image/pdflatex-image.pdf`（pdflatex 生成，74 KB，1 页含 1 张
图片），用于验证转换器与版面分析对「非本项目合成」的真实 PDF 不崩、不误报。
"""

from __future__ import annotations

from pathlib import Path

from convert_tool.infrastructure.converters.pdf import _pymupdf

TABLE_CELLS: tuple[tuple[str, ...], ...] = (
    ("Name", "Qty", "Price"),
    ("Apple", "12", "3.5"),
    ("Pear", "7", "4.2"),
)

EXPECTED_REGIONS = ("text", "table", "image", "header_footer", "formula")


def _draw_grid(page, columns, rows) -> None:
    for x in columns:
        page.draw_line((x, rows[0]), (x, rows[-1]), width=1)
    for y in rows:
        page.draw_line((columns[0], y), (columns[-1], y), width=1)


def _fill_cells(page, columns, rows, cells) -> None:
    for row_index, row in enumerate(cells):
        for column_index, value in enumerate(row):
            page.insert_text(
                (columns[column_index] + 5, rows[row_index] + 15),
                value,
                fontsize=9,
            )


def make_table_pdf(path: Path) -> list[list[str]]:
    """生成 3×3 线框表格 PDF，返回期望单元格矩阵。"""
    document = _pymupdf().open()
    page = document.new_page(width=420, height=300)
    columns = [50, 160, 270, 380]
    rows = [60, 100, 140, 180]
    _draw_grid(page, columns, rows)
    _fill_cells(page, columns, rows, TABLE_CELLS)
    document.save(path)
    document.close()
    return [list(row) for row in TABLE_CELLS]


CROSS_PAGE_FIRST = (
    ("Name", "Qty", "Price"),
    ("Apple", "12", "3.5"),
    ("Pear", "7", "4.2"),
)
CROSS_PAGE_SECOND = (
    ("Name", "Qty", "Price"),
    ("Grape", "9", "5.1"),
    ("Melon", "3", "6.8"),
)
BORDERLESS_CELLS = TABLE_CELLS


def make_cross_page_table_pdf(path: Path) -> list[list[str]]:
    """两页相同表头的线框表格，期望合并为表头 + 4 个数据行。"""
    document = _pymupdf().open()
    for cells in (CROSS_PAGE_FIRST, CROSS_PAGE_SECOND):
        page = document.new_page(width=420, height=300)
        columns = [50, 160, 270, 380]
        rows = [60, 100, 140, 180]
        _draw_grid(page, columns, rows)
        _fill_cells(page, columns, rows, cells)
    document.save(path)
    document.close()
    return [
        list(CROSS_PAGE_FIRST[0]),
        *[list(row) for row in CROSS_PAGE_FIRST[1:]],
        *[list(row) for row in CROSS_PAGE_SECOND[1:]],
    ]


def make_borderless_table_pdf(path: Path) -> list[list[str]]:
    """无框线、按列对齐排布的文本表格，期望由文本对齐策略检出。"""
    document = _pymupdf().open()
    page = document.new_page(width=420, height=300)
    for row_index, row in enumerate(BORDERLESS_CELLS):
        for column_index, value in enumerate(row):
            page.insert_text(
                (60 + column_index * 110, 80 + row_index * 34),
                value,
                fontsize=11,
            )
    document.save(path)
    document.close()
    return [list(row) for row in BORDERLESS_CELLS]


def make_realistic_report_pdf(path: Path) -> dict:
    """两页准真实报告：页眉页脚、标题章节、键值、公式、线框表、图片与跨页表头。

    返回可断言的期望结构；与 `real_world/pdflatex-image.pdf` 一起构成
    「复杂合成 + 真实工具链产物」双层评测集。
    """
    pymupdf = _pymupdf()
    document = pymupdf.open()

    first = document.new_page(width=595, height=842)
    first.insert_text((50, 40), "Quarterly Report 2026", fontsize=10)
    first.insert_text((50, 95), "Performance Analysis", fontsize=20)
    first.insert_text((50, 135), "1. Methodology", fontsize=14)
    first.insert_text((50, 170), "We measured throughput across three regions.", fontsize=10)
    first.insert_text((50, 195), "Author: Ada Lovelace", fontsize=10)
    first.insert_text((50, 225), "E = mc^2 ± 2 / x_i = y_1 ± 3", fontsize=11)
    columns = [50, 200, 350, 500]
    rows = [265, 300, 335, 370]
    _draw_grid(first, columns, rows)
    _fill_cells(first, columns, rows, CROSS_PAGE_FIRST)
    colour = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 90, 36))
    colour.set_rect(colour.irect, (200, 220, 255))
    first.insert_image(pymupdf.Rect(50, 420, 200, 480), stream=colour.tobytes("png"))
    first.insert_text((50, 800), "Page 1 / Confidential", fontsize=9)

    second = document.new_page(width=595, height=842)
    second.insert_text((50, 40), "Quarterly Report 2026", fontsize=10)
    _draw_grid(second, columns, rows)
    _fill_cells(second, columns, rows, CROSS_PAGE_SECOND)
    second.insert_text((50, 430), "The second page continues the same header layout.", fontsize=10)
    second.insert_text((50, 800), "Page 2 / Confidential", fontsize=9)

    document.save(path)
    document.close()
    return {
        "page_count": 2,
        "expected_regions": ("text", "table", "formula", "image", "header_footer"),
        "expected_table": [
            list(CROSS_PAGE_FIRST[0]),
            *[list(row) for row in CROSS_PAGE_FIRST[1:]],
            *[list(row) for row in CROSS_PAGE_SECOND[1:]],
        ],
        "expected_text_fragments": ("Performance Analysis", "Author: Ada Lovelace", "Methodology"),
    }


def make_merged_cell_table_pdf(path: Path) -> list[list[str]]:
    """3×3 线框表，首行前两列横向合并；返回合并后的可见矩阵。"""
    document = _pymupdf().open()
    page = document.new_page(width=420, height=300)
    columns = [50, 160, 270, 380]
    rows = [60, 100, 140, 180]
    for x in columns:
        # 首行跳过中间竖线，形成跨两列的合并单元格
        y0 = rows[1] if x == columns[1] else rows[0]
        page.draw_line((x, y0), (x, rows[-1]), width=1)
    for y in rows:
        page.draw_line((columns[0], y), (columns[-1], y), width=1)
    page.insert_text((60, 85), "Merged", fontsize=10)
    page.insert_text((280, 85), "C", fontsize=10)
    for row_index, y in enumerate(rows[1:-1], start=1):
        for column_index, x in enumerate(columns[:-1]):
            page.insert_text((x + 5, y + 15), f"r{row_index}c{column_index}", fontsize=8)
    document.save(path)
    document.close()
    return [
        ["Merged", "", "C"],
        ["r1c0", "r1c1", "r1c2"],
        ["r2c0", "r2c1", "r2c2"],
    ]


def make_nested_table_pdf(path: Path) -> dict[str, list[list[str]]]:
    """外层 2×2 表，右下单元格内嵌 2×2 表；返回还原后的期望矩阵。"""
    document = _pymupdf().open()
    page = document.new_page(width=500, height=400)
    ox = [50, 250, 450]
    oy = [50, 200, 350]
    for x in ox:
        page.draw_line((x, oy[0]), (x, oy[-1]), width=1)
    for y in oy:
        page.draw_line((ox[0], y), (ox[-1], y), width=1)
    page.insert_text((60, 70), "outer-a", fontsize=9)
    page.insert_text((260, 70), "outer-b", fontsize=9)
    page.insert_text((60, 220), "outer-c", fontsize=9)

    nx = [270, 350, 430]
    ny = [220, 280, 335]
    for x in nx:
        page.draw_line((x, ny[0]), (x, ny[-1]), width=1)
    for y in ny:
        page.draw_line((nx[0], y), (nx[-1], y), width=1)
    for value, (x, y) in {
        "n1": (275, 240),
        "n2": (355, 240),
        "n3": (275, 300),
        "n4": (355, 300),
    }.items():
        page.insert_text((x, y), value, fontsize=8)
    document.save(path)
    document.close()
    return {
        "outer": [
            ["outer-a", "outer-b"],
            ["outer-c", "【内嵌表格，已在独立工作表还原】"],
        ],
        "nested": [["n1", "n2"], ["n3", "n4"]],
    }


def make_scanned_pdf(path: Path, source: Path, zoom: float = 2.0) -> str:
    """把电子版 PDF 逐页渲染成图片型 PDF（无文本层），返回原文文本作为 OCR 真值。

    这是「没有真实扫描件样本」的替代方案：电子版 PDF 提供精确真值，渲染去除文本层
    后走真实的 OCR 链路，从而量化字级错误率——真实扫描件反而做不到这一点。
    """
    pymupdf = _pymupdf()
    original = pymupdf.open(str(source))
    try:
        expected = "\n".join(page.get_text("text") for page in original)
        scanned = pymupdf.open()
        try:
            matrix = pymupdf.Matrix(zoom, zoom)
            for page in original:
                pixmap = page.get_pixmap(matrix=matrix, alpha=False)
                new_page = scanned.new_page(width=page.rect.width, height=page.rect.height)
                new_page.insert_image(new_page.rect, stream=pixmap.tobytes("png"))
            scanned.save(str(path))
        finally:
            scanned.close()
    finally:
        original.close()
    return expected


TWO_COLUMN_LEFT = (
    "Left column paragraph one describes the research background.",
    "Left column paragraph two explains the measurement setup.",
    "Left column paragraph three summarises the findings.",
)
TWO_COLUMN_RIGHT = (
    "Right column paragraph one presents additional discussion.",
    "Right column paragraph two compares related work.",
    "Right column paragraph three concludes the analysis.",
)


def make_two_column_pdf(path: Path) -> tuple[str, ...]:
    """生成双栏 PDF，返回按阅读顺序（先左后右）排列的段落文本。

    文本按视觉顺序插入（先左栏全部再右栏全部），使 `get_text()` 的真值与
    版面阅读顺序一致；转换后若顺序错乱可通过召回率与逐页文本检出。
    """
    document = _pymupdf().open()
    page = document.new_page(width=595, height=842)
    for index, text in enumerate(TWO_COLUMN_LEFT):
        page.insert_text((50, 90 + index * 60), text, fontsize=10)
    for index, text in enumerate(TWO_COLUMN_RIGHT):
        page.insert_text((320, 90 + index * 60), text, fontsize=10)
    document.save(str(path))
    document.close()
    return (*TWO_COLUMN_LEFT, *TWO_COLUMN_RIGHT)


FLOATING_TEXT = (
    "The first paragraph introduces the figure placement.",
    "The second paragraph continues the narrative on the left side.",
    "The third paragraph closes the section before the summary.",
)


def make_floating_image_pdf(path: Path) -> dict[str, object]:
    """生成左侧文字 + 右侧浮动图的版面，返回文本真值与图片矩形信息。"""
    pymupdf = _pymupdf()
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    for index, text in enumerate(FLOATING_TEXT):
        page.insert_text((50, 100 + index * 70), text, fontsize=10)
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 120, 160))
    pixmap.set_rect(pixmap.irect, (200, 215, 235))
    image_rect = pymupdf.Rect(360, 90, 480, 250)
    page.insert_image(image_rect, stream=pixmap.tobytes("png"))
    document.save(str(path))
    document.close()
    return {"text": FLOATING_TEXT, "image_rect": tuple(image_rect)}


MIXED_LAYOUT_TEXT = (
    "Header: Quarterly Report 2026",
    "This paragraph describes ordinary business text in the document body.",
    "E = mc^2 ± 2 / x_i = y_1 ± 3",
    "Footer: Page 1 of 1",
    "T00",
    "T01",
    "T10",
    "T11",
)
MIXED_LAYOUT_TABLE = [["T00", "T01"], ["T10", "T11"]]


def make_mixed_layout_pdf(path: Path) -> tuple[str, ...]:
    """生成含页眉、正文、疑似公式、线框表、图片与页脚的混合版面 PDF。"""
    pymupdf = _pymupdf()
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)

    page.insert_text((72, 30), "Header: Quarterly Report 2026", fontsize=9)
    page.insert_text(
        (72, 200),
        "This paragraph describes ordinary business text in the document body.",
        fontsize=11,
    )
    page.insert_text((72, 260), "E = mc^2 \u00b1 2 / x_i = y_1 \u00b1 3", fontsize=11)
    page.insert_text((72, 815), "Footer: Page 1 of 1", fontsize=9)

    columns = [72, 200, 330]
    rows = [400, 440, 480]
    for x in columns:
        page.draw_line((x, rows[0]), (x, rows[-1]), width=1)
    for y in rows:
        page.draw_line((columns[0], y), (columns[-1], y), width=1)
    for row_index, y in enumerate(rows[:-1]):
        for column_index, x in enumerate(columns[:-1]):
            page.insert_text((x + 5, y + 15), f"T{row_index}{column_index}", fontsize=9)

    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False)
    pixmap.clear_with(180)
    page.insert_image(pymupdf.Rect(400, 300, 470, 370), stream=pixmap.tobytes("png"))

    document.save(path)
    document.close()
    return EXPECTED_REGIONS
