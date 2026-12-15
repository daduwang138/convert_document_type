"""Word / Excel / PPT → 图片：两段式（先 PDF 再渲染）的行为与降级提示。"""

from __future__ import annotations

from pathlib import Path

import pytest

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.docx_pdf import DocxToPdfConverter
from convert_tool.infrastructure.converters.office_image import (
    OfficeToImageConverter,
    SpreadsheetToImageConverter,
)
from convert_tool.infrastructure.converters.pdf import PdfToImageConverter


class _UnavailableRunner:
    available = False


class _FakeEngine:
    def __init__(self, supported: bool) -> None:
        self._supported = supported

    def supports(self, _source) -> bool:
        return self._supported


def _context(source: Path, target: Path, target_format: str) -> ConversionContext:
    key = ConversionKey(FileFormat(source.suffix.lstrip(".")), FileFormat(target_format))
    return ConversionContext(key, source, target)


def _make_docx(path: Path) -> None:
    from docx import Document

    document = Document()
    document.add_heading("转换测试", level=0)
    document.add_paragraph("这是一段用于验证 Word 转图片的中文正文。")
    document.save(str(path))


def test_docx_to_png_falls_back_to_builtin_renderer(tmp_path):
    """没有 Office/LibreOffice 时仍应出图（内置排版兜底），且是合法 PNG。"""
    source = tmp_path / "sample.docx"
    _make_docx(source)
    converter = OfficeToImageConverter(
        DocxToPdfConverter(_UnavailableRunner()), PdfToImageConverter()
    )
    out = tmp_path / "out.png"

    assert converter.convert(_context(source, out, "png")) is None
    assert out.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert out.stat().st_size > 1000


def test_docx_to_png_leaves_no_temp_pdf(tmp_path):
    """中间 PDF 必须清理，不能把临时文件落进用户的结果目录。"""
    source = tmp_path / "sample.docx"
    _make_docx(source)
    converter = OfficeToImageConverter(
        DocxToPdfConverter(_UnavailableRunner()), PdfToImageConverter()
    )

    converter.convert(_context(source, tmp_path / "out.png", "png"))
    assert list(tmp_path.glob("*.pdf")) == []


def test_spreadsheet_to_image_explains_missing_office(tmp_path):
    """Excel/PPT 无内置渲染器：缺套件时给出可执行的说明，而不是产出错版图片。"""
    source = tmp_path / "book.xlsx"
    source.write_bytes(b"not a real workbook")
    converter = SpreadsheetToImageConverter(
        _StubPdfConverter(), PdfToImageConverter(), _FakeEngine(supported=False)
    )

    with pytest.raises(ConversionError) as error:
        converter.convert(_context(source, tmp_path / "out.png", "png"))
    assert "Microsoft Office" in str(error.value) or "WPS" in str(error.value)


class _StubPdfConverter:
    """把任意源写成一张空白 PDF，用于验证「第二段渲染」确实被调用。"""

    def convert(self, context: ConversionContext) -> None:
        import pymupdf

        document = pymupdf.open()
        page = document.new_page(width=595, height=842)
        page.insert_text((72, 72), "stub")
        document.save(str(context.target_path))
        document.close()


def test_spreadsheet_to_image_with_available_engine(tmp_path):
    source = tmp_path / "book.xlsx"
    source.write_bytes(b"not a real workbook")
    converter = SpreadsheetToImageConverter(
        _StubPdfConverter(), PdfToImageConverter(), _FakeEngine(supported=True)
    )
    out = tmp_path / "out.png"

    assert converter.convert(_context(source, out, "png")) is None
    assert out.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
