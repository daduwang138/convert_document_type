"""PDF → DOCX 的目录页修复：pdf2docx 会把多行目录并成一个两端对齐段落。"""

from __future__ import annotations

import docx
import pytest
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.shared import Pt

from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.docx_toc import normalize_toc
from convert_tool.infrastructure.converters.pdf import PdfToDocxConverter

ENTRIES = [
    ("最高学历证书", "2"),
    ("最高学位证书", "3"),
    ("本科学位证明", "4"),
    ("本科学历证明", "5"),
    ("身份证", "6"),
    ("职称证", "7"),
]


def _pdf2docx_like_document(path):
    """还原 pdf2docx 0.5.13 对目录页的输出形态：一个 JUSTIFY 段落塞多个 run。"""
    document = docx.Document()
    document.add_paragraph("")
    title = document.add_paragraph("目录")
    title.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    block = document.add_paragraph()
    block.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    for name, page in ENTRIES:
        run = block.add_run(f"{name}{'.' * 40}{page}")
        run.font.size = Pt(12)
    document.save(str(path))


def test_toc_block_is_split_into_one_paragraph_per_entry(tmp_path):
    path = tmp_path / "toc.docx"
    _pdf2docx_like_document(path)

    assert normalize_toc(path) == 1

    paragraphs = docx.Document(str(path)).paragraphs
    entries = paragraphs[2:]
    assert len(entries) == len(ENTRIES)
    for paragraph, (name, page) in zip(entries, ENTRIES, strict=True):
        assert paragraph.alignment == WD_ALIGN_PARAGRAPH.LEFT
        assert paragraph.text == f"{name}\t{page}"
        stop = paragraph.paragraph_format.tab_stops[0]
        assert stop.alignment == WD_TAB_ALIGNMENT.RIGHT
        assert stop.leader == WD_TAB_LEADER.DOTS
        assert paragraph.runs[0].font.size == Pt(12)


def test_toc_split_when_each_entry_spans_several_runs(tmp_path):
    """真实 Word 导出的 PDF 里，一条目录常被切成「文字 / 点线 / 页码」三个 run。"""
    path = tmp_path / "toc_runs.docx"
    document = docx.Document()
    block = document.add_paragraph()
    block.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    for name, page in ENTRIES:
        block.add_run(name)
        block.add_run("." * 40)
        block.add_run(page)
    document.save(str(path))

    assert normalize_toc(path) == 1

    texts = [paragraph.text for paragraph in docx.Document(str(path)).paragraphs]
    assert texts == [f"{name}\t{page}" for name, page in ENTRIES]


def test_prose_paragraph_with_page_citation_is_untouched(tmp_path):
    path = tmp_path / "prose.docx"
    document = docx.Document()
    document.add_paragraph("目录说明见第 2 页，正文从第 3 页开始，其余内容略。")
    document.save(str(path))

    assert normalize_toc(path) == 0
    assert docx.Document(str(path)).paragraphs[0].text.startswith("目录说明")


def test_toc_title_is_centered_again(tmp_path):
    path = tmp_path / "toc.docx"
    _pdf2docx_like_document(path)
    normalize_toc(path)

    assert docx.Document(str(path)).paragraphs[1].alignment == WD_ALIGN_PARAGRAPH.CENTER


def test_plain_paragraphs_are_left_untouched(tmp_path):
    path = tmp_path / "plain.docx"
    document = docx.Document()
    paragraph = document.add_paragraph()
    paragraph.add_run("这是")
    paragraph.add_run("普通正文").bold = True
    paragraph.add_run("，没有点线页码。")
    document.save(str(path))

    assert normalize_toc(path) == 0
    assert docx.Document(str(path)).paragraphs[0].text == "这是普通正文，没有点线页码。"


def test_pdf_to_docx_end_to_end(tmp_path):
    pdf2docx = pytest.importorskip("pdf2docx")
    pymupdf = pytest.importorskip("pymupdf")

    pdf_path = tmp_path / "toc.pdf"
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((278, 110), "目录", fontname="china-s", fontsize=16)
    y = 160
    for name, number in ENTRIES:
        page.insert_text((90, y), name, fontname="china-s", fontsize=12)
        width = pymupdf.get_text_length(name, fontname="china-s", fontsize=12)
        x = 90 + width + 3
        while x < 500:
            page.insert_text((x, y), ".", fontname="china-s", fontsize=12)
            x += 4.0
        page.insert_text((508, y), number, fontname="china-s", fontsize=12)
        y += 26
    document.save(str(pdf_path))
    document.close()

    target = tmp_path / "toc.docx"
    context = ConversionContext(
        key=ConversionKey(FileFormat("pdf"), FileFormat("docx")),
        source_path=pdf_path,
        target_path=target,
        should_abort=None,
    )
    PdfToDocxConverter().convert(context)

    texts = [paragraph.text for paragraph in docx.Document(str(target)).paragraphs]
    assert "最高学历证书\t2" in texts
    assert "职称证\t7" in texts
    assert not any("........" in text for text in texts)
    assert pdf2docx is not None
