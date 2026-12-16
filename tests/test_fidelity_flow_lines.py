"""源行锁定 pass 的回归测试（封面表 + tab 拼接标题段场景）。"""

from __future__ import annotations

from pathlib import Path

import pymupdf
from docx import Document
from docx.oxml.ns import qn
from docx.shared import Pt


def _make_source_pdf(path: Path) -> None:
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((90, 90), "中央经济工作会议", fontname="china-s", fontsize=16)
    page.insert_text(
        (110, 120),
        "会议认为，当前经济发展环境出现许多新变化，要做好明年经济工作。",
        fontname="china-s",
        fontsize=10.5,
    )
    document.save(str(path))
    document.close()


def _make_docx(path: Path, *, with_tables: bool = True) -> None:
    document = Document()
    if with_tables:
        for _ in range(3):
            table = document.add_table(rows=1, cols=1)
            table.cell(0, 0).text = "封面"
    paragraph = document.add_paragraph()
    title = paragraph.add_run("中央经济工作会议")
    title.font.size = Pt(16)
    paragraph.add_run().add_tab()
    body = paragraph.add_run("会议认为，当前经济发展环境出现许多新变化，要做好明年经济工作。")
    body.font.size = Pt(10.5)
    document.save(str(path))


def test_flow_lines_splits_tab_merged_title_and_locks_source_lines(tmp_path):
    from convert_tool.infrastructure.converters.fidelity.flow_lines import restore_flow_lines

    pdf = tmp_path / "src.pdf"
    docx = tmp_path / "out.docx"
    _make_source_pdf(pdf)
    _make_docx(docx)

    assert restore_flow_lines(docx, pdf) == 1

    document = Document(str(docx))
    texts = [paragraph.text for paragraph in document.paragraphs]
    assert texts[0] == "中央经济工作会议"
    assert texts[1] == "会议认为，当前经济发展环境出现许多新变化，要做好明年经济工作。"
    assert not document.element.body.xpath(".//w:r/w:tab")
    second = document.paragraphs[1]
    spacing = second._p.find(qn("w:pPr")).find(qn("w:spacing"))
    assert spacing.get(qn("w:lineRule")) == "exact"
    ind = second._p.find(qn("w:pPr")).find(qn("w:ind"))
    assert ind.get(qn("w:left")) is not None
    assert ind.get(qn("w:firstLine")) is not None


def test_flow_lines_skips_document_without_cover_tables(tmp_path):
    from convert_tool.infrastructure.converters.fidelity.flow_lines import restore_flow_lines

    pdf = tmp_path / "src.pdf"
    docx = tmp_path / "out.docx"
    _make_source_pdf(pdf)
    _make_docx(docx, with_tables=False)
    before = docx.read_bytes()

    assert restore_flow_lines(docx, pdf) == 0
    assert docx.read_bytes() == before
