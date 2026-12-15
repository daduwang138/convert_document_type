"""P2 新增目标：PDF → XML / PDF → RTF / Excel → XML。"""

from __future__ import annotations

import xml.etree.ElementTree as ET

import pytest

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.pdf_rtf import PdfToRtfConverter
from convert_tool.infrastructure.converters.pdf_xml import PdfToXmlConverter
from convert_tool.infrastructure.converters.spreadsheet_xml import SpreadsheetToXmlConverter


def _context(source, target, source_format: str, target_format: str) -> ConversionContext:
    return ConversionContext(
        ConversionKey(FileFormat(source_format), FileFormat(target_format)), source, target
    )


def _sample_pdf(path):
    import pymupdf

    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((60, 80), "统计指标说明", fontsize=20, fontname="china-s")
    page.insert_text(
        (60, 120),
        "人口数 指一定时点、一定地区范围内有生命的个人总和。",
        fontsize=10,
        fontname="china-s",
    )
    page.insert_text((60, 132), "该指标用于衡量地区人口规模。", fontsize=10, fontname="china-s")
    document.new_page(width=595, height=842).insert_text(
        (60, 100), "第二页正文", fontsize=11, fontname="china-s"
    )
    document.save(path)
    document.close()
    return path


def test_pdf_to_xml_keeps_page_structure_and_text(tmp_path):
    source = _sample_pdf(tmp_path / "sample.pdf")
    target = tmp_path / "sample.xml"
    PdfToXmlConverter().convert(_context(source, target, "pdf", "xml"))

    root = ET.fromstring(target.read_text(encoding="utf-8"))
    assert root.tag == "pdf"
    assert root.get("pages") == "2"
    pages = root.findall("page")
    assert [page.get("number") for page in pages] == ["1", "2"]
    assert pages[0].get("width") == "595.00"

    heading = pages[0].find("heading")
    assert heading is not None and heading.text == "统计指标说明"
    assert heading.get("level") == "1"
    # 相邻两行正文应并成一个段落，而不是一段一行
    paragraphs = pages[0].findall("paragraph")
    assert len(paragraphs) == 1
    assert "该指标用于衡量地区人口规模" in paragraphs[0].text
    # 每个块都带 pt 坐标，供下游定位
    assert paragraphs[0].get("x") and paragraphs[0].get("y")


def test_pdf_to_xml_reports_scanned_file(tmp_path):
    import pymupdf

    document = pymupdf.open()
    document.new_page()
    blank = tmp_path / "blank.pdf"
    document.save(blank)
    document.close()

    with pytest.raises(ConversionError, match="没有文本层"):
        PdfToXmlConverter().convert(_context(blank, tmp_path / "blank.xml", "pdf", "xml"))


def test_pdf_to_rtf_fallback_emits_valid_rtf_with_unicode(tmp_path, monkeypatch):
    from convert_tool.infrastructure.converters import pdf_rtf

    # 强制走内置写出器，避免依赖本机是否装了 Word
    monkeypatch.setattr(pdf_rtf, "_office_rtf", lambda path: None)
    source = _sample_pdf(tmp_path / "rtf.pdf")
    target = tmp_path / "rtf.rtf"
    PdfToRtfConverter().convert(_context(source, target, "pdf", "rtf"))

    raw = target.read_text(encoding="latin-1")
    assert raw.startswith("{\\rtf1")
    assert raw.rstrip().endswith("}")
    assert "degraded=text-only" in raw
    assert "\\page" in raw  # 两页之间显式分页
    assert "\\u" in raw  # 中文以 \uN? 编码，不直接写 UTF-8 字节
    assert "统计" not in raw


def test_pdf_to_rtf_prefers_office_path_when_available(tmp_path, monkeypatch):
    import convert_tool.infrastructure.converters.pdf_rtf as pdf_rtf

    monkeypatch.setattr(pdf_rtf, "_office_rtf", lambda path: r"{\rtf1\ansi office}" + "\n")
    source = _sample_pdf(tmp_path / "office.pdf")
    target = tmp_path / "office.rtf"
    pdf_rtf.PdfToRtfConverter().convert(_context(source, target, "pdf", "rtf"))
    assert target.read_text(encoding="latin-1").startswith(r"{\rtf1\ansi office}")
    assert "degraded" not in target.read_text(encoding="latin-1")


def _sample_xlsx(path):
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "成绩表"
    sheet["A1"] = "姓名"
    sheet["B1"] = "成绩"
    sheet["A2"] = "张三"
    sheet["B2"] = 95
    sheet["A3"] = "李四"
    sheet["B3"] = 88.5
    sheet.merge_cells("A4:B4")
    sheet["A4"] = "合计 183.5"
    book.save(path)
    return path


def test_spreadsheet_to_spreadsheetml_is_excel_readable(tmp_path):
    source = _sample_xlsx(tmp_path / "sheet.xlsx")
    target = tmp_path / "sheet.xml"
    SpreadsheetToXmlConverter("spreadsheetml").convert(_context(source, target, "xlsx", "xml"))

    text = target.read_text(encoding="utf-8")
    assert 'progid="Excel.Sheet"' in text
    root = ET.fromstring(text)
    ns = {"ss": "urn:schemas-microsoft-com:office:spreadsheet"}
    worksheet = root.find("ss:Worksheet", ns)
    assert worksheet.get("{urn:schemas-microsoft-com:office:spreadsheet}Name") == "成绩表"
    cells = root.findall(".//ss:Cell", ns)
    assert any(
        cell.get("{urn:schemas-microsoft-com:office:spreadsheet}MergeAcross") == "1"
        for cell in cells
    )
    numbers = [
        data.text
        for data in root.findall(".//ss:Data", ns)
        if data.get("{urn:schemas-microsoft-com:office:spreadsheet}Type") == "Number"
    ]
    assert "95" in numbers and "88.5" in numbers


def test_spreadsheet_to_structure_xml_carries_cell_refs(tmp_path):
    source = _sample_xlsx(tmp_path / "sheet2.xlsx")
    target = tmp_path / "sheet2.xml"
    SpreadsheetToXmlConverter("structure").convert(_context(source, target, "xlsx", "xml"))

    root = ET.fromstring(target.read_text(encoding="utf-8"))
    sheet = root.find("sheet")
    assert sheet.get("name") == "成绩表"
    cells = {cell.get("ref"): cell for cell in root.iter("cell")}
    assert cells["B2"].text == "95"
    assert cells["B2"].get("type") == "number"
    assert cells["A1"].get("type") == "string"
    # 合并区只在左上角标 rowspan/colspan
    assert cells["A4"].get("colspan") == "2"
