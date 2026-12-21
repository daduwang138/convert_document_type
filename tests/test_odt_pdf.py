"""ODT → PDF：解析 content.xml 后走内置排版，WPS COM 打开 .odt 会挂起所以必须跳过。"""

from __future__ import annotations

import zipfile

import pymupdf
import pytest

from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.odt_pdf import OdtToPdfConverter, odt_to_docx

_CONTENT = """<?xml version="1.0" encoding="UTF-8"?>
<office:document-content
  xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
  xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"
  xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0"
  office:version="1.2">
  <office:body>
    <office:text>
      <text:h text:outline-level="1">季度工作报告</text:h>
      <text:p>正文段落一，含<text:span>行内文字</text:span>。</text:p>
      <text:list text:style-name="Numbering123">
        <text:list-item><text:p>第一项</text:p></text:list-item>
        <text:list-item><text:p>第二项</text:p></text:list-item>
      </text:list>
      <table:table>
        <table:table-row>
          <table:table-cell><text:p>项目</text:p></table:table-cell>
          <table:table-cell><text:p>数量</text:p></table:table-cell>
        </table:table-row>
        <table:table-row>
          <table:table-cell><text:p>格式矩阵</text:p></table:table-cell>
          <table:table-cell><text:p>96</text:p></table:table-cell>
        </table:table-row>
      </table:table>
    </office:text>
  </office:body>
</office:document-content>
"""


def _write_odt(path):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("mimetype", "application/vnd.oasis.opendocument.text")
        archive.writestr("content.xml", _CONTENT)
    return path


def _ctx(source, target):
    return ConversionContext(
        key=ConversionKey(FileFormat("odt"), FileFormat("pdf")),
        source_path=source,
        target_path=target,
    )


def _pdf_text(path):
    document = pymupdf.open(str(path))
    try:
        return "".join(page.get_text("text") for page in document)
    finally:
        document.close()


def test_odt_to_docx_keeps_headings_paragraphs_lists_and_tables(tmp_path):
    pytest.importorskip("docx")
    source = _write_odt(tmp_path / "sample.odt")

    document = odt_to_docx(source)

    paragraphs = [paragraph.text for paragraph in document.paragraphs]
    assert "季度工作报告" in paragraphs
    assert any("正文段落一" in line and "行内文字" in line for line in paragraphs)
    assert any("第一项" in line for line in paragraphs)
    cells = [cell.text for table in document.tables for row in table.rows for cell in row.cells]
    assert cells[:4] == ["项目", "数量", "格式矩阵", "96"]


class _FakeCom:
    def __init__(self, progid, is_wps):
        self._progid = progid
        self._is_wps = is_wps
        self.calls = 0

    def progid_for(self, _source):
        return self._progid

    def is_wps(self, _source):
        return self._is_wps

    def convert_to(self, source, target, _target_format):
        self.calls += 1
        document = pymupdf.open()
        document.new_page().insert_text((72, 72), "COM rendered")
        document.save(str(target))
        document.close()


class _Engine:
    def __init__(self, com):
        self.libreoffice = None
        self.com = com


def test_odt_to_pdf_skips_wps_com_and_renders_with_builtin(tmp_path):
    pytest.importorskip("docx")
    source = _write_odt(tmp_path / "sample.odt")
    target = tmp_path / "sample.pdf"
    # 本机 WPS 也会注册 Word.Application，这里模拟「名字像 Word、实际是 WPS」
    com = _FakeCom("Word.Application", is_wps=True)

    OdtToPdfConverter(_Engine(com)).convert(_ctx(source, target))

    assert com.calls == 0
    text = _pdf_text(target)
    assert "季度工作报告" in text
    assert "格式矩阵" in text


def test_odt_to_pdf_uses_real_word_com_when_available(tmp_path):
    pytest.importorskip("docx")
    source = _write_odt(tmp_path / "sample.odt")
    target = tmp_path / "sample.pdf"
    com = _FakeCom("Word.Application", is_wps=False)

    OdtToPdfConverter(_Engine(com)).convert(_ctx(source, target))

    assert com.calls == 1
    assert "COM rendered" in _pdf_text(target)


def test_odt_to_pdf_capability_available_without_office():
    from convert_tool.infrastructure.converters.factory import build_converter_registry

    registry = build_converter_registry(libreoffice_path=None)
    capability = registry.find(ConversionKey(FileFormat("odt"), FileFormat("pdf")))

    assert capability is not None
    assert capability.available is True


def test_odt_inline_images_survive_docx_and_pdf_fallback(tmp_path):
    pytest.importorskip("docx")
    from io import BytesIO

    from PIL import Image

    image_buffer = BytesIO()
    Image.new("RGB", (40, 30), (0, 180, 0)).save(image_buffer, format="PNG")
    content = """<?xml version="1.0" encoding="UTF-8"?>
<office:document-content
  xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
  xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"
  xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"
  xmlns:xlink="http://www.w3.org/1999/xlink">
  <office:body><office:text>
    <text:p>图片前正文<draw:frame><draw:image xlink:href="Pictures/pic.png"/></draw:frame>图片后正文</text:p>
  </office:text></office:body>
</office:document-content>
"""
    source = tmp_path / "image.odt"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("mimetype", "application/vnd.oasis.opendocument.text")
        archive.writestr("content.xml", content)
        archive.writestr("Pictures/pic.png", image_buffer.getvalue())

    document = odt_to_docx(source)
    assert len(document.inline_shapes) == 1
    assert "图片前正文" in document.paragraphs[0].text

    target = tmp_path / "image.pdf"
    OdtToPdfConverter(_Engine(_FakeCom(None, False))).convert(_ctx(source, target))
    pdf = pymupdf.open(str(target))
    try:
        assert len(pdf[0].get_images(full=True)) == 1
        text = "".join(page.get_text() for page in pdf).replace("\n", "")
        assert "图片前正文" in text and "图片后正文" in text
    finally:
        pdf.close()
