"""pdf2docx 分节承载空段落压缩：消除满页后的空白溢出页。"""

from __future__ import annotations

import io

from docx import Document
from docx.enum.section import WD_SECTION
from docx.oxml.ns import qn
from PIL import Image

from convert_tool.infrastructure.converters.section_marks import (
    compact_section_break_paragraphs,
    remove_blank_section_spacers,
)


def _png_bytes(dark: bool = False, size=(40, 20)) -> bytes:
    color = (0, 0, 0, 255) if dark else (255, 255, 255, 255)
    image = Image.new("RGBA", size, color)
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def _carrier_paragraphs(document):
    return [
        p
        for p in document.paragraphs
        if p._p.pPr is not None and p._p.pPr.find(qn("w:sectPr")) is not None
    ]


def test_empty_section_carrier_is_compacted(tmp_path) -> None:
    target = tmp_path / "sections.docx"
    doc = Document()
    doc.add_paragraph("第一页正文")
    doc.add_section(WD_SECTION.NEW_PAGE)
    doc.add_paragraph("第二页正文")
    doc.save(target)

    changed = compact_section_break_paragraphs(target)
    assert changed >= 1

    reopened = Document(str(target))
    carriers = _carrier_paragraphs(reopened)
    assert carriers
    for paragraph in carriers:
        spacing = paragraph._p.pPr.find(qn("w:spacing"))
        assert spacing is not None
        assert spacing.get(qn("w:before")) == "0"
        assert spacing.get(qn("w:after")) == "0"
        assert spacing.get(qn("w:lineRule")) == "exact"
        sizes = paragraph._p.pPr.findall(f"{qn('w:rPr')}/{qn('w:sz')}")
        assert sizes and all(size.get(qn("w:val")) == "2" for size in sizes)
        # 分节属性本身必须保留。
        assert paragraph._p.pPr.find(qn("w:sectPr")) is not None


def test_compaction_is_idempotent(tmp_path) -> None:
    target = tmp_path / "sections.docx"
    doc = Document()
    doc.add_section(WD_SECTION.NEW_PAGE)
    doc.save(target)

    first = compact_section_break_paragraphs(target)
    second = compact_section_break_paragraphs(target)
    assert first >= 1
    assert second == 0


def test_non_empty_section_paragraph_untouched(tmp_path) -> None:
    target = tmp_path / "sections.docx"
    doc = Document()
    doc.add_paragraph("挂在正文段落上的分节符")
    # 把 sectPr 挂到有文字的段落（模拟非空承载）。
    paragraph = doc.paragraphs[0]
    sect_pr = doc.sections[0]._sectPr
    # python-docx 的 body 级 sectPr 移动到该段落 pPr。
    doc.element.body.remove(sect_pr)
    paragraph._p.get_or_add_pPr().append(sect_pr)
    doc.save(target)

    changed = compact_section_break_paragraphs(target)
    assert changed == 0

    reopened = Document(str(target))
    p = reopened.paragraphs[0]
    assert p.text == "挂在正文段落上的分节符"
    spacing = p._p.pPr.find(qn("w:spacing"))
    assert spacing is None or spacing.get(qn("w:line")) != "20"


def test_blank_image_before_section_carrier_removed(tmp_path) -> None:
    target = tmp_path / "blank_spacer.docx"
    doc = Document()
    doc.add_paragraph("第一页正文")
    doc.add_picture(io.BytesIO(_png_bytes()), width=None)
    doc.add_section(WD_SECTION.NEW_PAGE)
    doc.add_paragraph("第二页正文")
    doc.save(target)

    removed = remove_blank_section_spacers(target)
    assert removed == 1

    reopened = Document(str(target))
    # 正文与分节都保留，仅空白图段落消失。
    texts = [p.text for p in reopened.paragraphs]
    assert "第一页正文" in texts and "第二页正文" in texts
    assert reopened.element.body.findall(f".//{qn('w:sectPr')}")


def test_real_image_before_section_carrier_retained(tmp_path) -> None:
    target = tmp_path / "real_image.docx"
    doc = Document()
    doc.add_paragraph("证书页")
    doc.add_picture(io.BytesIO(_png_bytes(dark=True)), width=None)
    doc.add_section(WD_SECTION.NEW_PAGE)
    doc.save(target)

    removed = remove_blank_section_spacers(target)
    assert removed == 0
    reopened = Document(str(target))
    assert reopened.element.body.findall(f".//{qn('a:blip')}")


def test_blank_image_not_at_section_end_retained(tmp_path) -> None:
    target = tmp_path / "mid_blank.docx"
    doc = Document()
    doc.add_paragraph("正文")
    doc.add_picture(io.BytesIO(_png_bytes()), width=None)
    doc.add_paragraph("图片后的正文")
    doc.add_section(WD_SECTION.NEW_PAGE)
    doc.save(target)

    removed = remove_blank_section_spacers(target)
    assert removed == 0
