from __future__ import annotations

from pathlib import Path

from convert_tool.infrastructure.converters.pdf import _pymupdf

TABLE_CELLS: tuple[tuple[str, ...], ...] = (
    ("Name", "Qty", "Price"),
    ("Apple", "12", "3.5"),
    ("Pear", "7", "4.2"),
)

EXPECTED_REGIONS = ("text", "table", "image", "header_footer", "formula")


def make_table_pdf(path: Path) -> list[list[str]]:
    """生成 3×3 线框表格 PDF，返回期望单元格矩阵。"""
    pymupdf = _pymupdf()
    document = pymupdf.open()
    page = document.new_page(width=420, height=300)
    columns = [50, 160, 270, 380]
    rows = [60, 100, 140, 180]
    for x in columns:
        page.draw_line((x, rows[0]), (x, rows[-1]), width=1)
    for y in rows:
        page.draw_line((columns[0], y), (columns[-1], y), width=1)
    for row_index, row in enumerate(TABLE_CELLS):
        for column_index, value in enumerate(row):
            page.insert_text(
                (columns[column_index] + 5, rows[row_index] + 15),
                value,
                fontsize=9,
            )
    document.save(path)
    document.close()
    return [list(row) for row in TABLE_CELLS]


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
    page.insert_text(
        (72, 260), "E = mc^2 \u00b1 2 / x_i = y_1 \u00b1 3", fontsize=11
    )
    page.insert_text((72, 815), "Footer: Page 1 of 1", fontsize=9)

    columns = [72, 200, 330]
    rows = [400, 440, 480]
    for x in columns:
        page.draw_line((x, rows[0]), (x, rows[-1]), width=1)
    for y in rows:
        page.draw_line((columns[0], y), (columns[-1], y), width=1)
    for row_index, y in enumerate(rows[:-1]):
        for column_index, x in enumerate(columns[:-1]):
            page.insert_text(
                (x + 5, y + 15), f"T{row_index}{column_index}", fontsize=9
            )

    pixmap = pymupdf.Pixmap(
        pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False
    )
    pixmap.clear_with(180)
    page.insert_image(
        pymupdf.Rect(400, 300, 470, 370), stream=pixmap.tobytes("png")
    )

    document.save(path)
    document.close()
    return EXPECTED_REGIONS
