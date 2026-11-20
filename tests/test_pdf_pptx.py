"""PDF → 可编辑 PPT：文本层按坐标重建，扫描件走 OCR 回退。"""
from __future__ import annotations

import pytest

from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.factory import build_converter_registry
from convert_tool.infrastructure.converters.scanned_pdf import OcrEditablePptxFallback
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from tests.test_scanned_docx import StubOcr

KEY = ConversionKey(FileFormat("pdf"), FileFormat("pptx"))


def _texts(pptx_path) -> list[str]:
    from pptx import Presentation

    presentation = Presentation(str(pptx_path))
    return [
        shape.text_frame.text
        for slide in presentation.slides
        for shape in slide.shapes
        if shape.has_text_frame
    ]


def test_pdf_with_text_layer_becomes_editable_slides(tmp_path):
    pytest.importorskip("pptx")
    import pymupdf

    pdf = tmp_path / "text.pdf"
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "Hello PPTX")
    document.save(pdf)
    document.close()
    out = tmp_path / "out.pptx"

    build_converter_registry().resolve(KEY).convert(ConversionContext(KEY, pdf, out))

    assert any("Hello PPTX" in text for text in _texts(out))


def test_scanned_pdf_falls_back_to_editable_ocr_slides(tmp_path):
    pytest.importorskip("pptx")
    storage = LocalFileStorage(tmp_path)
    ocr = StubOcr(storage)
    pdf = tmp_path / "scan.pdf"
    import pymupdf

    document = pymupdf.open()
    document.new_page()
    document.save(pdf)
    document.close()
    out = tmp_path / "out.pptx"

    registry = build_converter_registry(
        scanned_pptx_fallback=OcrEditablePptxFallback(ocr, storage)
    )
    registry.resolve(KEY).convert(ConversionContext(KEY, pdf, out))

    assert ocr.calls == 1
    assert _texts(out) == ["第一行\n第二行"]


def test_scanned_pdf_without_fallback_reports_clear_error(tmp_path):
    import pymupdf

    pdf = tmp_path / "scan.pdf"
    document = pymupdf.open()
    document.new_page()
    document.save(pdf)
    document.close()

    with pytest.raises(Exception, match="扫描件"):
        build_converter_registry().resolve(KEY).convert(
            ConversionContext(KEY, pdf, tmp_path / "out.pptx")
        )
