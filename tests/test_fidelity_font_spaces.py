"""流式版式两项确定性修复：英文空格恢复与残留 PDF 字体名重映射。"""

from __future__ import annotations

import pymupdf
from docx import Document
from docx.oxml.ns import qn

from convert_tool.infrastructure.converters.fidelity.font import apply_source_fonts
from convert_tool.infrastructure.converters.fidelity.spaces import restore_spaces


def _text_pdf(path, lines):
    pdf = pymupdf.open()
    page = pdf.new_page(width=595, height=842)
    y = 72
    for line in lines:
        page.insert_text((72, y), line, fontsize=11, fontname="helv")
        y += 18
    pdf.save(str(path))
    pdf.close()


def test_restore_spaces_inserts_missing_spaces_across_runs(tmp_path):
    pdf = tmp_path / "source.pdf"
    _text_pdf(pdf, ["Spectral reduction of sample covariance matrices"])
    target = tmp_path / "out.docx"
    document = Document()
    paragraph = document.add_paragraph()
    paragraph.add_run("Spectralred")
    paragraph.add_run("uctionofsamplecovariancematrices")
    document.save(str(target))

    changed = restore_spaces(target, pdf)

    assert changed == 1
    out = Document(str(target)).paragraphs[0]
    assert out.text == "Spectral reduction of sample covariance matrices"
    assert len(out.runs) == 2


def test_restore_spaces_skips_ambiguous_repeated_text(tmp_path):
    pdf = tmp_path / "source.pdf"
    _text_pdf(
        pdf,
        [
            "Spectral reduction of sample covariance matrices",
            "Spectral reduction of sample covariance matrices",
        ],
    )
    target = tmp_path / "out.docx"
    document = Document()
    document.add_paragraph("Spectralreductionofsamplecovariancematrices")
    document.save(str(target))

    assert restore_spaces(target, pdf) == 0
    assert Document(str(target)).paragraphs[0].text == "Spectralreductionofsamplecovariancematrices"


def test_restore_spaces_leaves_correct_text_and_cjk_untouched(tmp_path):
    pdf = tmp_path / "source.pdf"
    _text_pdf(pdf, ["Spectral reduction of sample covariance matrices"])
    target = tmp_path / "out.docx"
    document = Document()
    document.add_paragraph("Spectral reduction of sample covariance matrices")
    document.add_paragraph("中文段落不会因为英文规则被改写")
    document.save(str(target))

    assert restore_spaces(target, pdf) == 0
    paragraphs = [item.text for item in Document(str(target)).paragraphs]
    assert paragraphs[1] == "中文段落不会因为英文规则被改写"


def test_font_pass_remaps_raw_pdf_fonts_on_multiline_paragraphs(tmp_path):
    pdf = tmp_path / "source.pdf"
    _text_pdf(
        pdf,
        [
            "A paragraph spanning more than one line so span matching",
            "cannot match the whole paragraph as a single PDF line",
        ],
    )
    target = tmp_path / "out.docx"
    document = Document()
    paragraph = document.add_paragraph()
    run = paragraph.add_run(
        "A paragraph spanning more than one line so span matching "
        "cannot match the whole paragraph as a single PDF line"
    )
    run._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:ascii"), "CMR10")
    run._element.rPr.rFonts.set(qn("w:hAnsi"), "CMR10")
    preserved = document.add_paragraph()
    symbol_run = preserved.add_run("符号")
    symbol_run._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:ascii"), "Segoe UI Symbol")
    document.save(str(target))

    changed = apply_source_fonts(target, pdf)

    assert changed >= 1
    out = Document(str(target))
    fonts = out.paragraphs[0].runs[0]._element.rPr.rFonts
    assert fonts.get(qn("w:ascii")) == "Times New Roman"
    kept = out.paragraphs[1].runs[0]._element.rPr.rFonts
    assert kept.get(qn("w:ascii")) == "Segoe UI Symbol"
