"""源行锁定 pass 的回归测试（封面表场景 + 通用单栏中文页场景）。"""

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
    document.sections[0].left_margin = Pt(72)
    document.sections[0].top_margin = Pt(72)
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
    # 源 x=110pt，默认节左边距 72pt，段落相对缩进应为 38pt=760 twips。
    assert abs(int(ind.get(qn("w:left"))) - 760) <= 4
    assert ind.get(qn("w:firstLine")) is not None


def test_flow_lines_generic_single_column_document_uses_section_margin(tmp_path):
    from convert_tool.infrastructure.converters.fidelity.flow_lines import restore_flow_lines

    pdf = tmp_path / "src.pdf"
    docx = tmp_path / "out.docx"
    _make_source_pdf(pdf)
    _make_docx(docx, with_tables=False)
    # 源页顶留白由前置空段模拟；通用路径应把它对齐到源首行基线（y=90pt）。
    before = Document(str(docx))
    leading = before.add_paragraph()
    leading.paragraph_format.space_after = Pt(120)
    before.element.body.insert(0, leading._p)
    before.save(str(docx))

    assert restore_flow_lines(docx, pdf) == 1

    document = Document(str(docx))
    texts = [paragraph.text for paragraph in document.paragraphs]
    assert "中央经济工作会议" in texts
    assert "会议认为，当前经济发展环境出现许多新变化，要做好明年经济工作。" in texts
    assert not document.element.body.xpath(".//w:r/w:tab")
    body = next(p for p in document.paragraphs if p.text.startswith("会议认为"))
    ind = body._p.find(qn("w:pPr")).find(qn("w:ind"))
    assert abs(int(ind.get(qn("w:left"))) - 760) <= 4
    # 前置空段被复用为页顶占位，after 收缩到两行之间的真实页顶留白附近（<120pt）。
    first = document.paragraphs[0]
    after = first._p.find(qn("w:pPr")).find(qn("w:spacing")).get(qn("w:after"))
    assert 0 <= int(after) < 120 * 20


def test_flow_lines_rewrites_existing_break_in_generic_path(tmp_path):
    from convert_tool.infrastructure.converters.fidelity.flow_lines import restore_flow_lines

    pdf = tmp_path / "src.pdf"
    docx = tmp_path / "out.docx"
    _make_source_pdf(pdf)
    document = Document()
    paragraph = document.add_paragraph()
    title = paragraph.add_run("中央经济工作会议")
    title.font.size = Pt(16)
    paragraph.add_run().add_break()
    body = paragraph.add_run("会议认为，当前经济发展环境出现许多新变化，要做好明年经济工作。")
    body.font.size = Pt(10.5)
    document.save(str(docx))

    assert restore_flow_lines(docx, pdf) == 1
    document = Document(str(docx))
    texts = [p.text for p in document.paragraphs if p.text]
    assert texts[:2] == [
        "中央经济工作会议",
        "会议认为，当前经济发展环境出现许多新变化，要做好明年经济工作。",
    ]


def test_source_pages_treats_two_column_page_as_multi_column(tmp_path):
    from convert_tool.infrastructure.converters.fidelity.flow_lines import _source_pages

    pdf = tmp_path / "two_col.pdf"
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    for index in range(8):
        y = 100 + index * 20
        page.insert_text(
            (60, y), f"左栏第{index}行的中文内容足够长", fontname="china-s", fontsize=10.5
        )
        page.insert_text(
            (330, y), f"右栏第{index}行的中文内容足够长", fontname="china-s", fontsize=10.5
        )
    document.save(str(pdf))
    document.close()

    pages = _source_pages(pdf)
    assert pages[0]["single_column"] is False
