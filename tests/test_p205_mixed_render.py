"""P2-05 混合渲染：按页面坐标锚定图片/公式/未定区域，并复用矢量背景。"""

from __future__ import annotations

import base64
import io
import zipfile
from pathlib import Path

from docx import Document
from PIL import Image

from convert_tool.infrastructure.document_ir.model import (
    Box,
    Caption,
    DocumentModel,
    Evidence,
    Figure,
    Formula,
    Page,
    Paragraph,
    Provenance,
    Region,
    RegionType,
    Run,
    Source,
)
from convert_tool.infrastructure.document_ir.render.docx_reflow import (
    needs_mixed_layout,
    render_docx,
)


def _prov(box: Box, page: int = 0) -> Provenance:
    return Provenance(
        page=page, box=box, source=Source.TEXT_LAYER, evidence=Evidence.RULE, confidence=1.0
    )


def _para(text: str, box: Box) -> Paragraph:
    return Paragraph(runs=(Run(text),), provenance=_prov(box))


def _region(region_type: RegionType, block, box: Box) -> Region:
    return Region(type=region_type, box=box, evidence=Evidence.RULE, confidence=1.0, block=block)


def _png_uri() -> str:
    buffer = io.BytesIO()
    Image.new("RGB", (20, 10), (255, 0, 0)).save(buffer, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")


def test_needs_mixed_layout_detects_figure_formula_seal_and_undetermined():
    plain = DocumentModel(
        pages=(
            Page(
                index=0,
                width=595,
                height=842,
                regions=(
                    _region(
                        RegionType.BODY,
                        _para("正文", Box(72, 100, 400, 112)),
                        Box(72, 100, 400, 112),
                    ),
                ),
            ),
        )
    )
    assert not needs_mixed_layout(plain)

    figure = Figure(image_ref=_png_uri(), provenance=_prov(Box(100, 160, 300, 260)))
    page = Page(
        index=0,
        width=595,
        height=842,
        regions=(_region(RegionType.FIGURE, figure, Box(100, 160, 300, 260)),),
    )
    assert needs_mixed_layout(DocumentModel(pages=(page,)))

    undetermined = _region(
        RegionType.UNDETERMINED,
        _para("不确定文字", Box(60, 400, 200, 420)),
        Box(60, 400, 200, 420),
    )
    page = Page(index=0, width=595, height=842, regions=(undetermined,))
    assert needs_mixed_layout(DocumentModel(pages=(page,)))

    seal = _region(RegionType.SEAL, None, Box(380, 500, 480, 600))
    page = Page(index=0, width=595, height=842, regions=(seal,))
    assert needs_mixed_layout(DocumentModel(pages=(page,)))


def test_mixed_render_anchors_figure_formula_local_textbox_and_sections():
    figure = Figure(
        image_ref=_png_uri(),
        provenance=_prov(Box(100, 160, 300, 260)),
        image_format="png",
        caption=Caption(text="图 1 测试图", above=False),
    )
    formula = Formula(
        text="a/b",
        provenance=_prov(Box(200, 300, 320, 320)),
        display=True,
        latex=r"\frac{a}{b}",
    )
    page0_regions = (
        _region(RegionType.BODY, _para("第一页正文", Box(72, 60, 400, 72)), Box(72, 60, 400, 72)),
        _region(RegionType.FIGURE, figure, Box(100, 160, 300, 260)),
        _region(RegionType.FORMULA, formula, Box(200, 300, 320, 320)),
    )
    page0 = Page(index=0, width=595, height=842, regions=page0_regions)
    undetermined = _region(
        RegionType.UNDETERMINED,
        _para("不确定区域文字", Box(60, 400, 240, 430)),
        Box(60, 400, 240, 430),
    )
    seal = _region(RegionType.SEAL, None, Box(380, 500, 480, 600))
    page1 = Page(
        index=1,
        width=595,
        height=842,
        regions=(
            _region(
                RegionType.BODY, _para("第二页正文", Box(72, 60, 400, 72)), Box(72, 60, 400, 72)
            ),
            undetermined,
            seal,
        ),
    )
    model = DocumentModel(pages=(page0, page1))
    data = render_docx(model, mixed=True)

    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert xml.count("<wp:anchor") == 3
    assert 'behindDoc="0"' in xml
    assert "<w:txbxContent" in xml
    assert "oMath" in xml
    assert xml.count("<w:sectPr") >= 2
    assert "不确定区域文字" in xml
    assert 'relativeFrom="page"' in xml
    assert 'wrap="none"' in xml

    doc = Document(io.BytesIO(data))
    assert len(doc.sections) == 2
    assert doc.sections[1].header.is_linked_to_previous
    assert doc.sections[1].footer.is_linked_to_previous
    assert any("第一页正文" in p.text for p in doc.paragraphs)
    assert any("第二页正文" in p.text for p in doc.paragraphs)
    assert len(doc.inline_shapes) == 0


def test_mixed_render_reuses_vector_background_for_decoration_page(tmp_path: Path):
    import pymupdf

    pdf_path = tmp_path / "decor.pdf"
    document = pymupdf.open()
    page = document.new_page(width=300, height=200)
    for index in range(18):
        y = 10 + index * 8
        page.draw_line((10, y), (290, y + 3), color=(0.8, 0.1, 0.1), width=1)
    page.insert_text((20, 40), "装饰文本")
    document.save(str(pdf_path))
    document.close()

    model = DocumentModel(
        pages=(
            Page(
                index=0,
                width=300,
                height=200,
                regions=(
                    _region(
                        RegionType.BODY,
                        _para("装饰文本", Box(20, 30, 120, 45)),
                        Box(20, 30, 120, 45),
                    ),
                ),
            ),
        ),
        source_name="decor.pdf",
    )
    assert needs_mixed_layout(model, pdf_path)
    data = render_docx(model, mixed=True, source_pdf=pdf_path)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
        media = [name for name in archive.namelist() if name.startswith("word/media/")]
        media_bytes = archive.read(media[0]) if media else b""
    assert 'behindDoc="1"' in xml
    assert media
    image = Image.open(io.BytesIO(media_bytes)).convert("RGB")
    assert min(image.getextrema()[0]) < 250  # 矢量线条确实渲染进了背景图
    assert len(Document(io.BytesIO(data)).inline_shapes) == 0


def test_mixed_render_crops_untexted_undetermined_region_as_floating_image(tmp_path: Path):
    import pymupdf

    pdf_path = tmp_path / "uncertain.pdf"
    document = pymupdf.open()
    page = document.new_page(width=300, height=200)
    page.draw_rect(pymupdf.Rect(40, 60, 160, 140), color=(0, 0, 0), fill=(0.1, 0.8, 0.2))
    document.save(str(pdf_path))
    document.close()

    region = Region(
        type=RegionType.UNDETERMINED,
        box=Box(40, 60, 160, 140),
        evidence=Evidence.RULE,
        confidence=1.0,
        block=None,
    )
    model = DocumentModel(
        pages=(Page(index=0, width=300, height=200, regions=(region,)),),
        source_name="uncertain.pdf",
    )
    assert needs_mixed_layout(model, pdf_path)
    data = render_docx(model, mixed=True, source_pdf=pdf_path)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
        media = [name for name in archive.namelist() if name.startswith("word/media/")]
    assert 'behindDoc="0"' in xml
    assert 'relativeFrom="page"' in xml
    assert media
    assert len(Document(io.BytesIO(data)).inline_shapes) == 0
