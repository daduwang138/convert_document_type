"""OpenDocument 表格 / 演示（ODS / ODP）转换测试。"""

from __future__ import annotations

import zipfile

import pytest
from openpyxl import load_workbook
from pptx import Presentation

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.odf import (
    OdpToPptxConverter,
    OdsToCsvConverter,
    OdsToXlsxConverter,
)

ODS_XML = """<?xml version="1.0" encoding="UTF-8"?>
<office:document-content
 xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
 xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0"
 xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">
 <office:body><office:spreadsheet>
  <table:table table:name="数据表">
   <table:table-row>
    <table:table-cell office:value-type="string"><text:p>名称</text:p></table:table-cell>
    <table:table-cell office:value-type="string"><text:p>数量</text:p></table:table-cell>
    <table:table-cell office:value-type="string"><text:p>启用</text:p></table:table-cell>
   </table:table-row>
   <table:table-row>
    <table:table-cell office:value-type="string"><text:p>甲</text:p></table:table-cell>
    <table:table-cell office:value-type="float" office:value="12.5"><text:p>12.5</text:p></table:table-cell>
    <table:table-cell office:value-type="boolean" office:boolean-value="true"><text:p>TRUE</text:p></table:table-cell>
   </table:table-row>
   <table:table-row>
    <table:table-cell office:value-type="string" table:number-columns-spanned="2"><text:p>合并说明</text:p></table:table-cell>
    <table:table-cell table:number-columns-repeated="2"><text:p></text:p></table:table-cell>
   </table:table-row>
  </table:table>
  <table:table table:name="第二表">
   <table:table-row>
    <table:table-cell office:value-type="float" office:value="42"><text:p>42</text:p></table:table-cell>
   </table:table-row>
  </table:table>
 </office:spreadsheet></office:body>
</office:document-content>
"""

ODP_XML = """<?xml version="1.0" encoding="UTF-8"?>
<office:document-content
 xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
 xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"
 xmlns:presentation="urn:oasis:names:tc:opendocument:xmlns:presentation:1.0"
 xmlns:svg="urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0"
 xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"
 xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0">
 <office:body><office:presentation>
  <draw:page draw:name="第一页">
   <draw:frame svg:x="1.5cm" svg:y="1.2cm" svg:width="20cm" svg:height="3cm">
    <draw:text-box><text:p>季度汇报</text:p><text:p>2026 年第四季度</text:p></draw:text-box>
   </draw:frame>
   <presentation:notes><draw:frame><draw:text-box><text:p>备注不应导出</text:p></draw:text-box></draw:frame></presentation:notes>
  </draw:page>
  <draw:page draw:name="第二页">
   <draw:frame svg:x="1cm" svg:y="1cm" svg:width="18cm" svg:height="10cm">
    <draw:text-box>
     <text:p>要点一</text:p>
     <table:table><table:table-row>
      <table:table-cell><text:p>指标</text:p></table:table-cell>
      <table:table-cell><text:p>数值</text:p></table:table-cell>
     </table:table-row></table:table>
    </draw:text-box>
   </draw:frame>
  </draw:page>
 </office:presentation></office:body>
</office:document-content>
"""


def _write_odf(path, content: str) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("mimetype", "application/vnd.oasis.opendocument")
        archive.writestr("content.xml", content)


def test_ods_to_xlsx_keeps_sheets_types_and_merges(tmp_path) -> None:
    source = tmp_path / "book.ods"
    target = tmp_path / "book.xlsx"
    _write_odf(source, ODS_XML)
    key = ConversionKey(FileFormat("ods"), FileFormat("xlsx"))

    OdsToXlsxConverter().convert(ConversionContext(key, source, target))

    workbook = load_workbook(target)
    assert workbook.sheetnames == ["数据表", "第二表"]
    sheet = workbook["数据表"]
    assert [sheet.cell(1, col).value for col in range(1, 4)] == ["名称", "数量", "启用"]
    assert sheet.cell(2, 1).value == "甲"
    assert sheet.cell(2, 2).value == 12.5
    assert sheet.cell(2, 3).value is True
    assert sheet.cell(3, 1).value == "合并说明"
    assert "A3:B3" in {str(item) for item in sheet.merged_cells.ranges}
    assert workbook["第二表"].cell(1, 1).value == 42


def test_ods_to_csv_exports_first_sheet(tmp_path) -> None:
    source = tmp_path / "book.ods"
    target = tmp_path / "book.csv"
    _write_odf(source, ODS_XML)
    key = ConversionKey(FileFormat("ods"), FileFormat("csv"))

    OdsToCsvConverter().convert(ConversionContext(key, source, target))

    text = target.read_text(encoding="utf-8-sig")
    assert text.splitlines()[0] == "名称,数量,启用"
    assert "甲,12.5,True" in text
    assert "合并说明" in text
    assert "42" not in text


def test_odp_to_pptx_keeps_pages_paragraphs_and_skips_notes(tmp_path) -> None:
    source = tmp_path / "slides.odp"
    target = tmp_path / "slides.pptx"
    _write_odf(source, ODP_XML)
    key = ConversionKey(FileFormat("odp"), FileFormat("pptx"))

    OdpToPptxConverter().convert(ConversionContext(key, source, target))

    presentation = Presentation(target)
    assert len(presentation.slides) == 2
    first_texts = [
        paragraph.text
        for shape in presentation.slides[0].shapes
        if shape.has_text_frame
        for paragraph in shape.text_frame.paragraphs
    ]
    assert first_texts == ["季度汇报", "2026 年第四季度"]
    assert all("备注不应导出" not in text for text in first_texts)
    second_texts = [
        paragraph.text
        for shape in presentation.slides[1].shapes
        if shape.has_text_frame
        for paragraph in shape.text_frame.paragraphs
    ]
    assert "要点一" in second_texts
    assert any("指标 | 数值" in text for text in second_texts)


def test_odp_rejects_corrupt_package(tmp_path) -> None:
    source = tmp_path / "broken.odp"
    source.write_bytes(b"not a zip")
    target = tmp_path / "broken.pptx"
    key = ConversionKey(FileFormat("odp"), FileFormat("pptx"))

    with pytest.raises(ConversionError, match="不是合法的 ZIP 包"):
        OdpToPptxConverter().convert(ConversionContext(key, source, target))


def test_odp_to_pptx_keeps_page_size_and_embedded_images(tmp_path) -> None:
    from io import BytesIO

    from PIL import Image
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    from pptx.util import Inches

    xml = """<?xml version="1.0" encoding="UTF-8"?>
<office:document-content
 xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
 xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"
 xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0"
 xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0"
 xmlns:xlink="http://www.w3.org/1999/xlink"
 xmlns:svg="urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0"
 xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">
 <office:automatic-styles>
  <style:page-layout style:name="PM1">
   <style:page-layout-properties fo:page-width="28cm" fo:page-height="21cm"/>
  </style:page-layout>
 </office:automatic-styles>
 <office:body><office:presentation>
  <draw:page draw:name="第一页">
   <draw:frame svg:x="2cm" svg:y="3cm" svg:width="8cm" svg:height="4cm">
    <draw:image xlink:href="Pictures/pic.png"/>
   </draw:frame>
   <draw:frame svg:x="12cm" svg:y="3cm" svg:width="14cm" svg:height="1.5cm">
    <draw:text-box><text:p>图片说明</text:p></draw:text-box>
   </draw:frame>
  </draw:page>
 </office:presentation></office:body>
</office:document-content>
"""
    image_buffer = BytesIO()
    Image.new("RGB", (120, 60), (0, 180, 0)).save(image_buffer, format="PNG")
    source = tmp_path / "slides.odp"
    with zipfile.ZipFile(source, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("mimetype", "application/vnd.oasis.opendocument.presentation")
        archive.writestr("content.xml", xml)
        archive.writestr("Pictures/pic.png", image_buffer.getvalue())
    target = tmp_path / "slides.pptx"
    key = ConversionKey(FileFormat("odp"), FileFormat("pptx"))

    OdpToPptxConverter().convert(ConversionContext(key, source, target))

    presentation = Presentation(target)
    assert presentation.slide_width == pytest.approx(int(Inches(28 / 2.54)))
    assert presentation.slide_height == pytest.approx(int(Inches(21 / 2.54)))
    shapes = list(presentation.slides[0].shapes)
    pictures = [shape for shape in shapes if shape.shape_type == MSO_SHAPE_TYPE.PICTURE]
    assert len(pictures) == 1
    picture = pictures[0]
    cm = 1 / 2.54
    assert picture.left == pytest.approx(int(Inches(2 * cm)), abs=2)
    assert picture.top == pytest.approx(int(Inches(3 * cm)), abs=2)
    assert picture.width == pytest.approx(int(Inches(8 * cm)), abs=2)
    assert picture.height == pytest.approx(int(Inches(4 * cm)), abs=2)
    assert any(shape.has_text_frame and shape.text_frame.text == "图片说明" for shape in shapes)
