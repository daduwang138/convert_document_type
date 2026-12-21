"""PDF → 可编辑 PPT：文本层按坐标重建，扫描件走 OCR 回退。"""

from __future__ import annotations

import pytest

from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.factory import build_converter_registry
from convert_tool.infrastructure.converters.pdf_pptx import PdfToPptxConverter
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

    registry = build_converter_registry(scanned_pptx_fallback=OcrEditablePptxFallback(ocr, storage))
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


def test_pdf_pptx_preserves_page_size_fonts_colors_and_layout(tmp_path):
    pytest.importorskip("pptx")
    import pymupdf
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    pdf = tmp_path / "styled.pdf"
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 100), "Big Title", fontsize=24, color=(1, 0, 0), fontname="hebo")
    page.insert_text((72, 140), "Normal body text", fontsize=11, color=(0, 0, 0))
    document.save(pdf)
    document.close()
    out = tmp_path / "out.pptx"

    PdfToPptxConverter().convert(ConversionContext(KEY, pdf, out))

    presentation = Presentation(str(out))
    assert round(presentation.slide_width / 12700) == 595
    assert round(presentation.slide_height / 12700) == 842
    shapes = list(presentation.slides[0].shapes)
    assert len(shapes) == 2
    assert all(shape.shape_type == MSO_SHAPE_TYPE.TEXT_BOX for shape in shapes)
    title = next(shape for shape in shapes if shape.text_frame.text == "Big Title")
    assert round(title.left / 12700) == 72
    assert 72 <= title.top / 12700 <= 76
    run = title.text_frame.paragraphs[0].runs[0]
    assert run.font.size.pt == 24
    assert run.font.bold is True
    assert run.font.italic is False
    assert run.font.name == "Arial"
    assert run.font.color.rgb == RGBColor(255, 0, 0)
    body = next(shape for shape in shapes if "Normal body text" in shape.text_frame.text)
    body_run = body.text_frame.paragraphs[0].runs[0]
    assert body_run.font.size.pt == 11
    assert body_run.font.bold is False
    assert body_run.font.color.rgb == RGBColor(0, 0, 0)


def test_pdf_pptx_keeps_graphics_as_text_free_background(tmp_path):
    pytest.importorskip("pptx")
    from io import BytesIO

    import pymupdf
    from PIL import Image
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    pdf = tmp_path / "graphics.pdf"
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 100), "REDTITLE", fontsize=24, color=(1, 0, 0), fontname="hebo")
    page.draw_rect(pymupdf.Rect(72, 180, 300, 260), color=(0, 0, 1), fill=(0.9, 0.9, 1), width=2)
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), 0)
    pixmap.clear_with(200)
    page.insert_image(pymupdf.Rect(72, 300, 172, 400), pixmap=pixmap)
    document.save(pdf)
    document.close()
    out = tmp_path / "out.pptx"

    PdfToPptxConverter().convert(ConversionContext(KEY, pdf, out))

    slide = Presentation(str(out)).slides[0]
    shapes = list(slide.shapes)
    assert shapes[0].shape_type == MSO_SHAPE_TYPE.PICTURE
    assert round(shapes[0].width / 12700) == 595
    assert shapes[0].image.content_type == "image/jpeg"
    assert [shape.text_frame.text for shape in shapes[1:]] == ["REDTITLE"]
    # 背景里原始红字已被擦除（避免与可编辑文本框重影），矢量框线/图片保留。
    image = Image.open(BytesIO(shapes[0].image.blob)).convert("RGB")

    def pixels(box):
        raw = image.crop(box).tobytes()
        return list(zip(raw[0::3], raw[1::3], raw[2::3], strict=False))

    red_pixels = [
        pixel
        for pixel in pixels((120, 130, 420, 240))
        if pixel[0] > 200 and pixel[1] < 80 and pixel[2] < 80
    ]
    assert red_pixels == []
    blue_pixels = [
        pixel for pixel in pixels((130, 350, 620, 540)) if pixel[2] > 150 and pixel[0] < 120
    ]
    assert blue_pixels


def test_pdf_pptx_fits_later_pages_to_first_slide_size(tmp_path):
    pytest.importorskip("pptx")
    import pymupdf
    from pptx import Presentation

    pdf = tmp_path / "mixed.pdf"
    document = pymupdf.open()
    first = document.new_page(width=595, height=842)
    first.insert_text((72, 72), "Portrait Page")
    second = document.new_page(width=842, height=595)
    second.insert_text((84, 84), "Landscape Page")
    document.save(pdf)
    document.close()
    out = tmp_path / "out.pptx"

    PdfToPptxConverter().convert(ConversionContext(KEY, pdf, out))

    presentation = Presentation(str(out))
    assert len(presentation.slides) == 2
    assert round(presentation.slide_width / 12700) == 595
    assert round(presentation.slide_height / 12700) == 842
    landscape = next(
        shape
        for shape in presentation.slides[1].shapes
        if shape.has_text_frame and "Landscape Page" in shape.text_frame.text
    )
    scale = min(595 / 842, 842 / 595)
    offset_x = (595 - 842 * scale) / 2
    offset_y = (842 - 595 * scale) / 2
    assert abs(landscape.left / 12700 - (84 * scale + offset_x)) < 1.0
    assert (84 - 16) * scale + offset_y < landscape.top / 12700 < 84 * scale + offset_y
