"""HTML / 纯文本 → PDF 的纯 Python 兜底（无 LibreOffice 时）。"""

from __future__ import annotations

import pymupdf

from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.markdown_pdf import (
    HtmlToPdfConverter,
    TextToPdfConverter,
)


class _NoRunner:
    available = False


def _text(path):
    document = pymupdf.open(str(path))
    try:
        return "".join(page.get_text("text") for page in document)
    finally:
        document.close()


def test_html_to_pdf_fallback_without_libreoffice(tmp_path):
    source = tmp_path / "page.html"
    source.write_text("<h1>Title</h1><p>Hello HTML 2026</p>", encoding="utf-8")
    target = tmp_path / "out.pdf"

    HtmlToPdfConverter(_NoRunner()).convert(
        ConversionContext(ConversionKey(FileFormat("html"), FileFormat("pdf")), source, target)
    )

    text = _text(target)
    assert "Title" in text
    assert "Hello HTML 2026" in text


def test_text_to_pdf_fallback_without_libreoffice(tmp_path):
    source = tmp_path / "note.txt"
    source.write_text("Plain line one\nLine two 2026", encoding="utf-8")
    target = tmp_path / "out.pdf"

    TextToPdfConverter(_NoRunner()).convert(
        ConversionContext(ConversionKey(FileFormat("txt"), FileFormat("pdf")), source, target)
    )

    text = _text(target)
    assert "Plain line one" in text
    assert "Line two 2026" in text


def test_html_to_pdf_capability_available_without_libreoffice():
    from convert_tool.infrastructure.converters.factory import build_converter_registry

    registry = build_converter_registry(libreoffice_path=None)
    for source in ("html", "txt"):
        capability = registry.find(ConversionKey(FileFormat(source), FileFormat("pdf")))
        assert capability is not None
        assert capability.available is True
