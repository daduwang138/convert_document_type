"""扫描件表格感知回退的契约与端到端测试。"""

from __future__ import annotations

import pytest

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import (
    ConversionKey,
    Document,
    FileFormat,
    OcrLine,
    OcrPage,
    OcrStatus,
)
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.scanned_table import (
    OcrTableDocxFallback,
    has_box_recognition,
)

KEY = ConversionKey(FileFormat("pdf"), FileFormat("docx"))


class BoxEngine:
    """返回固定坐标文本框的假引擎，用于验证行列重建。"""

    def __init__(self, boxes=None) -> None:
        self._boxes = boxes or []
        self.status = OcrStatus("fake-box", True, "")

    def recognize(self, document: Document) -> tuple[OcrPage, ...]:
        return ()

    def recognize_image_boxes(self, image: bytes) -> tuple[OcrLine, ...]:
        return tuple(self._boxes)


class PlainEngine:
    """不支持区域识别的引擎，用于验证构造期拒绝。"""

    status = OcrStatus("fake-plain", True, "")

    def recognize(self, document: Document) -> tuple[OcrPage, ...]:
        return ()


def _line(text: str, x: float, y: float) -> OcrLine:
    return OcrLine(text=text, bbox=(x, y, x + 40, y + 16))


def test_has_box_recognition():
    assert has_box_recognition(BoxEngine()) is True
    assert has_box_recognition(PlainEngine()) is False


def test_constructor_rejects_engine_without_box_recognition():
    with pytest.raises(ConversionError, match="区域级识别"):
        OcrTableDocxFallback(PlainEngine())


def test_document_to_tables_rebuilds_matrix():
    from convert_tool.infrastructure.converters.scanned_table import document_to_tables

    boxes = [
        _line("Name", 50, 50),
        _line("Price", 200, 50),
        _line("Apple 3 ． 5", 50, 100),
        _line("4 ， 2", 200, 100),
    ]
    engine = BoxEngine(boxes)
    tables = document_to_tables(engine, [b"png"])
    assert tables == [[["Name", "Price"], ["Apple 3.5", "4.2"]]]


def test_document_to_tables_returns_empty_for_sparse_boxes():
    from convert_tool.infrastructure.converters.scanned_table import document_to_tables

    tables = document_to_tables(BoxEngine([_line("only", 50, 50)]), [b"png"])
    assert tables == [[]]


def test_runtime_ocr_scanned_pdf_rebuilds_table(tmp_path):
    """真实运行时 OCR：扫描件表格重建出可编辑 Word 表格。

    不绑定具体引擎——RapidOCR / Tesseract / Windows OCR 的识别能力不同，
    只断言结构正确与关键单元格命中，各引擎的精度基线由 eval_conversion 记录。
    """
    from convert_tool.infrastructure.ocr.factory import build_runtime_ocr_engine
    from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
    from tests.fixtures.eval_samples import make_scanned_pdf, make_table_pdf

    storage = LocalFileStorage(tmp_path)
    engine = build_runtime_ocr_engine(storage=storage)
    if not engine.status.available:
        pytest.skip("OCR 不可用")
    source = tmp_path / "source.pdf"
    make_table_pdf(source)
    scan = tmp_path / "scan.pdf"
    make_scanned_pdf(scan, source)
    target = tmp_path / "out.docx"

    OcrTableDocxFallback(engine).convert(ConversionContext(KEY, scan, target))

    from docx import Document

    document = Document(str(target))
    assert len(document.tables) == 1
    matrix = [[cell.text for cell in row.cells] for row in document.tables[0].rows]
    assert len(matrix) == 3
    assert all(len(row) == 3 for row in matrix)
    flat = [value for row in matrix for value in row]
    assert {"Name", "Price", "Apple", "Pear", "12", "7"} <= set(flat)
    # 小数点误读必须被归一化（无论哪个引擎产生）
    assert "4.2" in flat
    assert not any("．" in value or "，" in value for value in flat)


def test_single_column_boxes_fall_back_to_paragraphs(tmp_path, monkeypatch):
    """单栏扫描页不构成表格时，必须写为段落而不是丢弃整页。"""
    from convert_tool.infrastructure.converters import scanned_table as module

    boxes = tuple(_line(f"line {index}", 60.0, 80.0 + index * 30) for index in range(6))
    engine = BoxEngine(boxes)
    monkeypatch.setattr(module, "render_document_images", lambda *_args, **_kwargs: [b"png"])

    target = tmp_path / "out.docx"
    fallback = OcrTableDocxFallback(engine)
    fallback.convert(ConversionContext(KEY, tmp_path / "scan.pdf", target))

    from docx import Document

    document = Document(str(target))
    assert not document.tables
    written = [paragraph.text for paragraph in document.paragraphs if paragraph.text.strip()]
    assert len(written) == 6


def test_write_table_preserves_source_column_widths_and_row_heights(tmp_path):
    """源表列宽/行高要按比例写进 Word，而不是所有列等分（A3 试卷表比例失真）。"""
    import re
    import zipfile

    from docx import Document
    from docx.shared import Cm

    from convert_tool.infrastructure.converters.scanned_table import _write_table

    document = Document()
    matrix = [["项目", "分数段", "人数"], ["", "0", "5"], ["", "13.5%", "29.7%"]]
    merges = ((0, 0, 1, 0), (1, 1, 1, 2))
    _write_table(
        document,
        matrix,
        merges,
        Cm(27.3),
        column_widths=(100.0, 300.0, 200.0),
        row_heights=(50.0, 100.0, 200.0),
    )
    target = tmp_path / "table.docx"
    document.save(str(target))
    xml = zipfile.ZipFile(target).read("word/document.xml").decode("utf-8")
    table_xml = re.findall(r"<w:tbl>.*?</w:tbl>", xml, re.S)[0]
    grid = re.search(r"<w:tblGrid>.*?</w:tblGrid>", table_xml, re.S).group(0)
    columns = [int(value) for value in re.findall(r'<w:gridCol w:w="(\d+)"', grid)]
    assert abs(columns[0] / columns[1] - 1 / 3) < 0.01
    assert abs(columns[2] / columns[1] - 2 / 3) < 0.01
    rows = re.findall(r"<w:tr[ >].*?</w:tr>", table_xml, re.S)
    heights = [int(value) for value in re.findall(r'<w:trHeight w:val="(\d+)"', table_xml)]
    assert len(heights) == 3
    assert abs(heights[1] - heights[0] * 2) <= 1
    assert abs(heights[2] / heights[0] - 4) < 0.05
    # 合并单元格 tcW 要覆盖跨列宽度之和（「人数」跨第 1、2 列），否则 Word 里列宽回退。
    row1_cells = re.findall(r"<w:tc>.*?</w:tc>", rows[1], re.S)
    merged_widths = [
        int(re.search(r'<w:tcW[^>]*w:w="(\d+)"', cell).group(1)) for cell in row1_cells
    ]
    assert abs(merged_widths[1] - (columns[1] + columns[2])) <= 1


def test_write_table_uses_page_relative_scale_for_small_table(tmp_path):
    """页面几何已知时，小网格按源页比例缩放，不能拉满版心把行高放大到整页溢出。"""
    import re
    import zipfile

    from docx import Document
    from docx.shared import Cm

    from convert_tool.infrastructure.converters.scanned_table import _write_table

    document = Document()
    matrix = [["a", "b", "c"], ["1", "2", "3"], ["4", "5", "6"], ["7", "8", "9"]]
    # 模拟 052 封面：A4 200dpi 图 1653x2339 px，只检出 181px 宽、352px 高的局部网格。
    _write_table(
        document,
        matrix,
        (),
        Cm(21.0 - 2 * 1.2),
        column_widths=(32.0, 18.0, 131.0),
        row_heights=(89.0, 87.0, 88.0, 88.0),
        page_geometry=(21.0, 29.7, 1653, 2339),
    )
    target = tmp_path / "small.docx"
    document.save(str(target))
    xml = zipfile.ZipFile(target).read("word/document.xml").decode("utf-8")
    table_xml = re.findall(r"<w:tbl>.*?</w:tbl>", xml, re.S)[0]
    grid = re.search(r"<w:tblGrid>.*?</w:tblGrid>", table_xml, re.S).group(0)
    columns = [int(value) for value in re.findall(r'<w:gridCol w:w="(\d+)"', grid)]
    # 181px * 21cm/1653px ≈ 2.30cm（≈1304 twips），远小于版心 18.6cm。
    total_twips = sum(columns)
    assert 1200 <= total_twips <= 1400, total_twips
    heights = [int(value) for value in re.findall(r'<w:trHeight w:val="(\d+)"', table_xml)]
    assert len(heights) == 4
    # 352px * 21/1653 ≈ 4.47cm（≈2534 twips），不应放大到 36cm。
    assert sum(heights) <= 2700, sum(heights)


def test_write_table_caps_table_to_content_area_when_source_is_full_bleed(tmp_path):
    """源表几乎占满页宽时也不能超过版心宽度与版心高度。"""
    import re
    import zipfile

    from docx import Document
    from docx.shared import Cm

    from convert_tool.infrastructure.converters.scanned_table import _write_table

    document = Document()
    matrix = [["a", "b"], ["1", "2"]]
    _write_table(
        document,
        matrix,
        (),
        Cm(21.0 - 2 * 1.2),
        column_widths=(1600.0, 100.0),
        row_heights=(2000.0, 1000.0),
        page_geometry=(21.0, 29.7, 1653, 2339),
    )
    target = tmp_path / "full.docx"
    document.save(str(target))
    xml = zipfile.ZipFile(target).read("word/document.xml").decode("utf-8")
    table_xml = re.findall(r"<w:tbl>.*?</w:tbl>", xml, re.S)[0]
    grid = re.search(r"<w:tblGrid>.*?</w:tblGrid>", table_xml, re.S).group(0)
    columns = [int(value) for value in re.findall(r'<w:gridCol w:w="(\d+)"', grid)]
    # 版心 18.6cm ≈ 10545 twips
    assert sum(columns) <= 10560
    heights = [int(value) for value in re.findall(r'<w:trHeight w:val="(\d+)"', table_xml)]
    # 版心高 27.3cm ≈ 15477 twips
    assert sum(heights) <= 15500
