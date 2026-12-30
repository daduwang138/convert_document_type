"""零依赖栏级阅读顺序：双栏 PDF 按栏输出，单栏保持原顺序。"""

from __future__ import annotations

from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.pdf_markdown import PdfToMarkdownConverter
from convert_tool.infrastructure.converters.reading_order import detect_columns, order_blocks


def _line(text: str, x0: float, y0: float, size: float = 11, spanning: bool = False) -> dict:
    return {
        "bbox": (x0, y0, x0 + 40, y0 + 12),
        "spans": [{"text": text, "size": size}],
        "spanning": spanning,
    }


def _texts(elements) -> list[str]:
    return [element["spans"][0]["text"] for element in elements]


def test_detect_columns_finds_two_columns():
    lines = [_line("L", 50, 100 + i * 20) for i in range(4)]
    lines += [_line("R", 350, 100 + i * 20) for i in range(4)]

    columns = detect_columns(lines, 600)

    assert columns is not None
    assert len(columns) == 2
    assert columns[0][1] < columns[1][0]  # 左栏右边界 < 右栏左边界


def test_detect_columns_returns_none_for_single_column():
    lines = [_line("A", 50, 100 + i * 20) for i in range(6)]

    assert detect_columns(lines, 600) is None


def test_order_blocks_restores_column_reading_order():
    # 故意交错：右1 左1 右2 左2 ...
    lines: list[dict] = []
    for index in range(4):
        lines.append(_line(f"R{index}", 350, 100 + index * 30))
        lines.append(_line(f"L{index}", 50, 100 + index * 30))

    assert _texts(order_blocks(lines)) == [
        "L0",
        "L1",
        "L2",
        "L3",
        "R0",
        "R1",
        "R2",
        "R3",
    ]


def test_order_blocks_puts_heading_first_and_footer_last():
    lines = [_line("TITLE", 250, 40, size=22, spanning=True)]
    for index in range(3):
        lines.append(_line(f"R{index}", 350, 100 + index * 30))
        lines.append(_line(f"L{index}", 50, 100 + index * 30))
    lines.append(_line("FOOTER", 250, 480, spanning=True))

    ordered = _texts(order_blocks(lines))

    assert ordered[0] == "TITLE"
    assert ordered[-1] == "FOOTER"
    assert ordered[1:4] == ["L0", "L1", "L2"]
    assert ordered[4:7] == ["R0", "R1", "R2"]


def test_order_blocks_keeps_single_column_y_order():
    lines = [_line(f"L{i}", 50, 100 + i * 25) for i in range(5)]

    assert _texts(order_blocks(lines)) == ["L0", "L1", "L2", "L3", "L4"]


def test_order_blocks_tolerates_few_elements():
    lines = [_line("B", 50, 100), _line("A", 300, 100)]

    assert _texts(order_blocks(lines)) == ["B", "A"]  # 同 y 按 x 升序


def test_pdf_to_markdown_uses_column_order(tmp_path):
    import pymupdf

    pdf = tmp_path / "two_col.pdf"
    document = pymupdf.open()
    page = document.new_page(width=600, height=500)
    page.insert_text((200, 40), "TITLE", fontsize=20, fontname="china-s")
    for index in range(4):
        page.insert_text((330, 100 + index * 30), f"RIGHT-{index + 1}", fontsize=11)
        page.insert_text((50, 100 + index * 30), f"LEFT-{index + 1}", fontsize=11)
    document.save(pdf)
    document.close()

    key = ConversionKey(FileFormat("pdf"), FileFormat("md"))
    out = tmp_path / "out.md"
    PdfToMarkdownConverter().convert(ConversionContext(key, pdf, out))

    rendered = [line for line in out.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert rendered == [
        "# TITLE",
        "LEFT-1",
        "LEFT-2",
        "LEFT-3",
        "LEFT-4",
        "RIGHT-1",
        "RIGHT-2",
        "RIGHT-3",
        "RIGHT-4",
    ]


def test_pdf_to_markdown_single_column_unchanged(tmp_path):
    import pymupdf

    pdf = tmp_path / "one_col.pdf"
    document = pymupdf.open()
    page = document.new_page()
    for index in range(4):
        page.insert_text((72, 72 + index * 24), f"LINE-{index + 1}")
    document.save(pdf)
    document.close()

    key = ConversionKey(FileFormat("pdf"), FileFormat("md"))
    out = tmp_path / "out.md"
    PdfToMarkdownConverter().convert(ConversionContext(key, pdf, out))

    rendered = [line for line in out.read_text(encoding="utf-8").splitlines() if line.strip()]
    # 默认走语义文档模型渲染：4 行连续正文合并成一个段落，顺序保持不变。
    assert rendered == ["LINE-1 LINE-2 LINE-3 LINE-4"]


def test_looks_multi_column_with_spanning_bridge():
    """跨栏标题把两栏 x 区间桥接时，左边缘双峰仍能识别双栏。"""
    from convert_tool.infrastructure.converters.reading_order import looks_multi_column

    blocks = [
        {"bbox": (50, 20, 550, 40), "spans": [{"text": "标题", "size": 16}], "spanning": True},
    ]
    blocks += [{"bbox": (50, 60 + i * 20, 280, 80 + i * 20)} for i in range(4)]
    blocks += [{"bbox": (310, 60 + i * 20, 550, 80 + i * 20)} for i in range(4)]

    assert looks_multi_column(blocks, 600)


def test_looks_multi_column_false_for_single_column():
    from convert_tool.infrastructure.converters.reading_order import looks_multi_column

    blocks = [{"bbox": (50, 60 + i * 20, 550, 80 + i * 20)} for i in range(6)]

    assert not looks_multi_column(blocks, 600)


def test_pdf_to_text_orders_shuffled_two_columns(tmp_path):
    import pymupdf

    from convert_tool.infrastructure.converters.pdf import PdfToTextConverter

    pdf = tmp_path / "shuffled.pdf"
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    for index in range(3):
        page.insert_text((330, 100 + index * 18), f"RIGHT {index + 1}", fontsize=11)
    for index in range(3):
        page.insert_text((60, 100 + index * 18), f"LEFT {index + 1}", fontsize=11)
    page.insert_text((60, 60), "TITLE", fontsize=18)
    document.save(pdf)
    document.close()
    out = tmp_path / "out.txt"
    key = ConversionKey(FileFormat("pdf"), FileFormat("txt"))
    PdfToTextConverter().convert(ConversionContext(key, pdf, out))
    lines = [line for line in out.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert lines == ["TITLE", "LEFT 1", "LEFT 2", "LEFT 3", "RIGHT 1", "RIGHT 2", "RIGHT 3"]
