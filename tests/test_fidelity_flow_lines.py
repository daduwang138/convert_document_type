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
    # 中文行允许约 1.4em 的负右余量，避免字体替换后末字差 1–2pt 被自然折行。
    assert int(ind.get(qn("w:right"))) == -294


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
    from convert_tool.infrastructure.converters.fidelity.flow_source import _source_pages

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


def test_source_pages_merges_adjacent_mixed_size_label_and_body(tmp_path):
    from convert_tool.infrastructure.converters.fidelity.flow_source import _source_pages

    pdf = tmp_path / "mixed_baseline.pdf"
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    # 专利段号 10.5pt 与中文正文 12pt 的基线可相差约 1.3pt，但水平相邻且属于同一行。
    page.insert_text((65, 140.0), "[0001]", fontname="helv", fontsize=10.5)
    page.insert_text((112, 141.3), "中文正文同一行内容", fontname="china-s", fontsize=12)
    # 英文数学公式的相邻碎片即使字号/基线接近，也不能借中文专利规则合并。
    page.insert_text((65, 190.0), "x", fontname="helv", fontsize=10.5)
    page.insert_text((82, 191.3), "+1", fontname="helv", fontsize=12)
    # 同基线但水平距离很远的左右内容不能借放宽阈值合并。
    page.insert_text((65, 240.0), "LEFT", fontname="helv", fontsize=10.5)
    page.insert_text((430, 241.2), "RIGHT", fontname="helv", fontsize=12)
    document.save(str(pdf))
    document.close()

    lines = _source_pages(pdf)[0]["lines"]
    first = next(line for line in lines if "[0001]" in line["compact"])
    assert "中文正文同一行内容" in first["compact"]
    formula_parts = [line for line in lines if line["compact"] in {"x", "+1"}]
    assert len(formula_parts) == 2
    far_pairs = [line for line in lines if "LEFT" in line["compact"] or "RIGHT" in line["compact"]]
    assert len(far_pairs) == 2


def test_source_pages_accepts_english_single_column_with_centered_formulas(tmp_path):
    """英文单栏数学页：大量居中公式从右半页起笔，但正文跨中线，不能误判多栏。"""
    from convert_tool.infrastructure.converters.fidelity.flow_source import _source_pages

    pdf = tmp_path / "single_col_math.pdf"
    document = pymupdf.open()
    page = document.new_page(width=612, height=792)
    for index in range(8):
        y = 100 + index * 22
        page.insert_text(
            (66, y),
            "This is a full width body line that crosses the page center for testing.",
            fontname="times-roman",
            fontsize=10.5,
        )
        # 居中公式行从右半页起笔，模拟旧「右半页起笔比例」启发式的误判源。
        page.insert_text(
            (300, y + 11), "E = mc^2 + integral f(x) dx", fontname="times-roman", fontsize=10.5
        )
    document.save(str(pdf))
    document.close()

    pages = _source_pages(pdf)
    assert pages[0]["single_column"] is True


def test_flow_lines_keeps_english_line_width_with_negative_indent(tmp_path):
    """源 x 小于节左边距时保留负缩进，并给行末留负余量，避免长行自动折成两行。"""
    from convert_tool.infrastructure.converters.fidelity.flow_lines import restore_flow_lines

    pdf = tmp_path / "en.pdf"
    docx = tmp_path / "en.docx"
    source = pymupdf.open()
    page = source.new_page(width=612, height=792)
    page.insert_text(
        (66, 100),
        "A long English body line that must stay exactly one line after conversion.",
        fontname="times-roman",
        fontsize=12,
    )
    source.save(str(pdf))
    source.close()

    document = Document()
    document.sections[0].left_margin = Pt(72)
    document.sections[0].top_margin = Pt(61)
    paragraph = document.add_paragraph()
    run = paragraph.add_run(
        "A long English body line that must stay exactly one line after conversion."
    )
    run.font.size = Pt(12)
    document.save(str(docx))

    assert restore_flow_lines(docx, pdf) == 1
    document = Document(str(docx))
    body = next(p for p in document.paragraphs if p.text)
    ind = body._p.find(qn("w:pPr")).find(qn("w:ind"))
    assert int(ind.get(qn("w:left"))) < 0
    assert int(ind.get(qn("w:right"))) < 0


def test_source_pages_ignores_rotated_margin_watermark(tmp_path):
    """页边竖排水印不是正文流，不能进入源行序列顶开整页间距。"""
    from convert_tool.infrastructure.converters.fidelity.flow_source import _source_pages

    pdf = tmp_path / "rotated.pdf"
    document = pymupdf.open()
    page = document.new_page(width=612, height=792)
    page.insert_text(
        (100, 100),
        "Before the watermark paragraph that stays on the normal text flow.",
        fontname="times-roman",
        fontsize=11,
    )
    page.insert_text(
        (20, 600),
        "arXiv:2310.06825v1  [cs.CL]  10 Oct 2023",
        fontname="times-roman",
        fontsize=18,
        rotate=90,
    )
    page.insert_text(
        (100, 130),
        "After the watermark paragraph that must keep normal line spacing.",
        fontname="times-roman",
        fontsize=11,
    )
    document.save(str(pdf))
    document.close()

    lines = _source_pages(pdf)[0]["lines"]
    assert [line["compact"] for line in lines] == [
        "Beforethewatermarkparagraphthatstaysonthenormaltextflow.",
        "Afterthewatermarkparagraphthatmustkeepnormallinespacing.",
    ]


def test_flow_lines_does_not_lock_huge_footnote_gap_as_paragraph_spacing(tmp_path):
    """页底脚注与正文的巨大基线差不能被锁成 w:before，否则会把下一页顶开。"""
    from convert_tool.infrastructure.converters.fidelity.flow_lines import restore_flow_lines

    pdf = tmp_path / "gap.pdf"
    docx = tmp_path / "gap.docx"
    source = pymupdf.open()
    page = source.new_page(width=595, height=842)
    page.insert_text(
        (100, 100),
        "Body line near the top of the page with normal text.",
        fontname="times-roman",
        fontsize=11,
    )
    page.insert_text(
        (100, 760),
        "2https://example.com/very-long-footnote-url",
        fontname="times-roman",
        fontsize=9.5,
    )
    source.save(str(pdf))
    source.close()

    document = Document()
    document.sections[0].left_margin = Pt(72)
    first = document.add_paragraph("Body line near the top of the page with normal text.")
    first.paragraph_format.space_before = Pt(0)
    second = document.add_paragraph("2https://example.com/very-long-footnote-url")
    second.paragraph_format.space_before = Pt(12)
    document.save(str(docx))

    assert restore_flow_lines(docx, pdf) == 2
    document = Document(str(docx))
    footnote = document.paragraphs[1]
    spacing = footnote._p.find(qn("w:pPr")).find(qn("w:spacing"))
    before = int(spacing.get(qn("w:before")) or 0)
    assert before < 2000, before


def test_flow_lines_page_top_alignment_skips_pages_starting_with_drawing(tmp_path):
    """页首已有图片对象时，不能拿图片下方题注的基线再算页顶留白把它往下顶。"""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    from convert_tool.infrastructure.converters.fidelity.flow_lines import restore_flow_lines

    pdf = tmp_path / "figure_page.pdf"
    docx = tmp_path / "figure_page.docx"
    source = pymupdf.open()
    for pno in range(2):
        page = source.new_page(width=595, height=842)
        page.insert_text(
            (100, 100),
            f"Page {pno + 1} body line that starts near the top margin.",
            fontname="times-roman",
            fontsize=11,
        )
    source.save(str(pdf))
    source.close()

    document = Document()
    document.add_paragraph("Page 1 body line that starts near the top margin.")
    breaker = document.add_paragraph()
    sect_pr = OxmlElement("w:sectPr")
    sect_type = OxmlElement("w:type")
    sect_type.set(qn("w:val"), "nextPage")
    sect_pr.append(sect_type)
    breaker._p.get_or_add_pPr().append(sect_pr)
    figure = document.add_paragraph()
    figure.paragraph_format.space_after = Pt(0)
    run = OxmlElement("w:r")
    drawing = OxmlElement("w:drawing")
    run.append(drawing)
    figure._p.append(run)
    document.add_paragraph("Page 2 body line that starts near the top margin.")
    document.save(str(docx))

    assert restore_flow_lines(docx, pdf) == 2
    document = Document(str(docx))
    drawing_paragraph = next(p for p in document.paragraphs if p._p.xpath("./w:r/w:drawing"))
    spacing = drawing_paragraph._p.find(qn("w:pPr")).find(qn("w:spacing"))
    assert int(spacing.get(qn("w:after")) or 0) == 0


def test_flow_lines_generic_path_skips_tab_aligned_table_rows(tmp_path):
    """通用路径不能重写 w:tab 多列表格行，否则会丢 tab 停靠位并折行溢出。"""
    from convert_tool.infrastructure.converters.fidelity.flow_lines import restore_flow_lines

    pdf = tmp_path / "tabs.pdf"
    docx = tmp_path / "tabs.docx"
    source = pymupdf.open()
    page = source.new_page(width=595, height=842)
    long_line = "Body paragraph without tabs that is long enough to cross the page center."
    page.insert_text((100, 100), long_line, fontname="times-roman", fontsize=11)
    source.save(str(pdf))
    source.close()

    document = Document()
    document.add_paragraph(long_line)
    row = document.add_paragraph()
    for column, value in enumerate(("Model", "Pretrained", "60.1%", "68.2%", "75.3%")):
        if column:
            row.add_run().add_tab()
        row.add_run(value)
    document.save(str(docx))

    assert restore_flow_lines(docx, pdf) == 1
    document = Document(str(docx))
    row = document.paragraphs[-1]
    assert len(row._p.xpath(".//w:tab")) == 4
    assert row._p.find(qn("w:pPr")) is None


def test_flow_lines_locks_merged_patent_label_paragraphs(tmp_path):
    """多个专利段号被合并成带 Tab 的一段时，不能按多列表格行跳过。"""
    from convert_tool.infrastructure.converters.fidelity.flow_lines import restore_flow_lines

    first = "[0058]本实施例中的物理环境数据可包括环境信息和基础数据。"
    second = "[0059]本实施例中的环境信息可包括局点名称环境规模和类型版本。"
    pdf = tmp_path / "patent.pdf"
    docx = tmp_path / "patent.docx"
    source = pymupdf.open()
    page = source.new_page(width=595, height=842)
    page.insert_text((65, 100), first, fontname="china-s", fontsize=12)
    page.insert_text((65, 118), second, fontname="china-s", fontsize=12)
    source.save(str(pdf))
    source.close()

    document = Document()
    document.sections[0].left_margin = Pt(72)
    paragraph = document.add_paragraph()
    for index, (label, body) in enumerate(
        (
            ("[0058]", "本实施例中的物理环境数据可包括环境信息和基础数据。"),
            ("[0059] ", "本实施例中的环境信息可包括局点名称环境规模和类型版本。"),
        )
    ):
        paragraph.add_run(label)
        paragraph.add_run().add_tab()
        if index == 1:
            paragraph.add_run().add_tab()
        paragraph.add_run(body)
    document.save(str(docx))

    assert restore_flow_lines(docx, pdf) == 1

    document = Document(str(docx))
    rewritten = next(p for p in document.paragraphs if "[0058]" in p.text)
    assert len(rewritten._p.xpath(".//w:br")) == 1
    assert rewritten.text.count("\t") == 3
    spacing = rewritten._p.find(qn("w:pPr")).find(qn("w:spacing"))
    assert spacing.get(qn("w:lineRule")) == "exact"


def test_flow_lines_splits_centered_title_lines_by_center(tmp_path):
    """居中多行标题中心对齐但每行起点不同，应各自成段，不能都拉回第一行起点。"""
    from convert_tool.infrastructure.converters.fidelity.flow_lines import restore_flow_lines

    pdf = tmp_path / "title.pdf"
    docx = tmp_path / "title.docx"
    source = pymupdf.open()
    page = source.new_page(width=595, height=842)
    page.insert_text((214, 260), "年度发展报告", fontname="china-s", fontsize=28)
    page.insert_text((256, 323), "正式版", fontname="china-s", fontsize=28)
    source.save(str(pdf))
    source.close()

    document = Document()
    document.sections[0].left_margin = Pt(72)
    document.sections[0].top_margin = Pt(72)
    paragraph = document.add_paragraph()
    run = paragraph.add_run("年度发展报告")
    run.font.size = Pt(28)
    paragraph.add_run().add_break()
    second = paragraph.add_run("正式版")
    second.font.size = Pt(28)
    document.save(str(docx))

    assert restore_flow_lines(docx, pdf) == 1
    document = Document(str(docx))
    texts = [p.text for p in document.paragraphs if p.text]
    assert texts == ["年度发展报告", "正式版"]
    lefts = [
        int(p._p.find(qn("w:pPr")).find(qn("w:ind")).get(qn("w:left")))
        for p in document.paragraphs
        if p.text
    ]
    assert lefts[1] > lefts[0]


def test_flow_lines_strips_rotated_watermark_from_body_paragraph(tmp_path):
    """pdf2docx 把页边竖排水印并进 Abstract 时，应先剥掉水印再锁行并清除超大段前距。"""
    from convert_tool.infrastructure.converters.fidelity.flow_lines import restore_flow_lines

    pdf = tmp_path / "watermark_body.pdf"
    docx = tmp_path / "watermark_body.docx"
    source = pymupdf.open()
    page = source.new_page(width=612, height=792)
    page.insert_text((280, 110), "Abstract", fontname="times-roman", fontsize=11)
    page.insert_text(
        (20, 600),
        "arXiv:2310.06825v1  [cs.CL]  10 Oct 2023",
        fontname="times-roman",
        fontsize=18,
        rotate=90,
    )
    source.save(str(pdf))
    source.close()

    document = Document()
    document.sections[0].left_margin = Pt(72)
    document.sections[0].top_margin = Pt(72)
    paragraph = document.add_paragraph()
    paragraph.paragraph_format.space_before = Pt(400)
    watermark = paragraph.add_run("arXiv:2310.06825v1  [cs.CL]  10 Oct 2023")
    watermark.font.size = Pt(18)
    paragraph.add_run().add_break()
    abstract = paragraph.add_run("Abstract")
    abstract.font.size = Pt(11)
    document.save(str(docx))

    assert restore_flow_lines(docx, pdf) == 1
    document = Document(str(docx))
    texts = [p.text for p in document.paragraphs if p.text]
    assert texts == ["Abstract"]
    spacing = document.paragraphs[0]._p.find(qn("w:pPr")).find(qn("w:spacing"))
    assert int(spacing.get(qn("w:before")) or 0) < 1600


def test_flow_lines_drops_adjacent_duplicate_footnote_paragraph(tmp_path):
    """pdf2docx/text_rescue 重复输出的相邻同文脚注只保留一段。"""
    from convert_tool.infrastructure.converters.fidelity.flow_lines import restore_flow_lines

    pdf = tmp_path / "dup.pdf"
    docx = tmp_path / "dup.docx"
    line = "This is a duplicated footnote text long enough to be treated as body copy."
    source = pymupdf.open()
    page = source.new_page(width=612, height=792)
    page.insert_text((72, 100), line, fontname="times-roman", fontsize=11)
    source.save(str(pdf))
    source.close()

    document = Document()
    document.add_paragraph(line)
    document.add_paragraph(line.replace(" ", ""))
    document.save(str(docx))

    assert restore_flow_lines(docx, pdf) == 1
    document = Document(str(docx))
    assert [p.text for p in document.paragraphs if p.text] == [line]


def test_flow_lines_relaxes_narrow_right_indent_on_unmatched_formula(tmp_path):
    """未锁定的公式段若带 pdf2docx 巨大右缩进，会挤成窄列折行，应放宽行末。"""
    from convert_tool.infrastructure.converters.fidelity.flow_lines import restore_flow_lines

    pdf = tmp_path / "formula_indent.pdf"
    docx = tmp_path / "formula_indent.docx"
    source = pymupdf.open()
    page = source.new_page(width=612, height=792)
    page.insert_text(
        (72, 100),
        "A normal body line that should be matched by the flow pass.",
        fontname="times-roman",
        fontsize=11,
    )
    source.save(str(pdf))
    source.close()

    document = Document()
    document.add_paragraph("A normal body line that should be matched by the flow pass.")
    formula = document.add_paragraph("E = ∫ f(x) dx")
    formula.paragraph_format.left_indent = Pt(150)
    formula.paragraph_format.right_indent = Pt(120)
    document.save(str(docx))

    assert restore_flow_lines(docx, pdf) == 1
    document = Document(str(docx))
    formula = document.paragraphs[-1]
    ind = formula._p.find(qn("w:pPr")).find(qn("w:ind"))
    assert int(ind.get(qn("w:right"))) < -100, ind.get(qn("w:right"))


def test_flow_lines_removes_spurious_in_page_section_break(tmp_path):
    """单栏流式页内 pdf2docx 插入的 continuous/nextColumn 分节应合并，不能拆成多页。"""
    from docx.oxml import OxmlElement

    from convert_tool.infrastructure.converters.fidelity.flow_lines import restore_flow_lines

    pdf = tmp_path / "inpage_break.pdf"
    docx = tmp_path / "inpage_break.docx"
    first = "First paragraph on the single source page stays on the same page."
    second = "Second paragraph on the same source page must continue afterwards."
    source = pymupdf.open()
    page = source.new_page(width=612, height=792)
    page.insert_text((72, 100), first, fontname="times-roman", fontsize=11)
    page.insert_text((72, 130), second, fontname="times-roman", fontsize=11)
    source.save(str(pdf))
    source.close()

    document = Document()
    document.add_paragraph(first)
    breaker = document.add_paragraph()
    sect_pr = OxmlElement("w:sectPr")
    sect_type = OxmlElement("w:type")
    sect_type.set(qn("w:val"), "nextColumn")
    sect_pr.append(sect_type)
    breaker._p.get_or_add_pPr().append(sect_pr)
    document.add_paragraph(second)
    document.save(str(docx))

    assert restore_flow_lines(docx, pdf) >= 1
    document = Document(str(docx))
    assert [p.text for p in document.paragraphs if p.text] == [first, second]
    sections = document.element.body.xpath(".//w:pPr/w:sectPr")
    assert len(sections) == 1
    assert sections[0].find(qn("w:type")).get(qn("w:val")) == "continuous"


def test_dominant_baseline_prefers_main_text_over_fraction_fragment():
    """同一 PDF 行里的分式碎片基线偏移不能带偏整行基线。"""
    from convert_tool.infrastructure.converters.fidelity.flow_source import _dominant_baseline

    spans = [
        {"text": "1", "origin": (0.0, 96.0), "size": 7.0},
        {"text": "2∂xxu+ψW", "origin": (0.0, 100.0), "size": 10.0},
    ]
    assert _dominant_baseline(spans, 96.0) == 100.0


def test_match_source_lines_skips_only_short_orphans_in_order():
    """允许跳过 ≤3 字的孤立分式碎片，长行不能跳过且必须按顺序消费。"""
    from convert_tool.infrastructure.converters.fidelity.flow_match import _match_source_lines

    lines = [
        {"page": 0, "compact": "alphabeta"},
        {"page": 0, "compact": "1"},
        {"page": 0, "compact": "gammadelta"},
    ]
    matched = _match_source_lines("alphabetagammadelta", lines, 0)
    assert matched is not None
    assert [line["compact"] for line in matched[0]] == ["alphabeta", "gammadelta"]
    assert matched[1] == 3
    # 长度 4 的“长行”不能当孤儿跳过。
    blocked = [
        {"page": 0, "compact": "alpha"},
        {"page": 0, "compact": "long"},
        {"page": 0, "compact": "beta"},
    ]
    assert _match_source_lines("alphabeta", blocked, 0) is None
    assert _match_source_lines("alphalongbeta", blocked, 0) is not None


def test_flow_lines_restores_source_spaces_when_docx_drops_fragment(tmp_path):
    """docx 丢掉孤立分式碎片后仍应匹配源行，并按源行补回英文空格。"""
    from convert_tool.infrastructure.converters.fidelity.flow_lines import restore_flow_lines

    pdf = tmp_path / "orphan.pdf"
    docx = tmp_path / "orphan.docx"
    first_line = "Alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu"
    last_line = "Nu xi omicron pi rho sigma tau upsilon phi chi psi omega alpha beta"
    source = pymupdf.open()
    page = source.new_page(width=612, height=792)
    page.insert_text((72, 100), first_line, fontname="times-roman", fontsize=11)
    page.insert_text((72, 113), "1", fontname="times-roman", fontsize=7)
    page.insert_text((72, 126), last_line, fontname="times-roman", fontsize=11)
    source.save(str(pdf))
    source.close()

    document = Document()
    document.sections[0].left_margin = Pt(72)
    document.add_paragraph((first_line + " " + last_line).replace(" ", ""))
    document.save(str(docx))

    assert restore_flow_lines(docx, pdf) == 1
    restored = Document(str(docx))
    text = "\n".join(p.text for p in restored.paragraphs if p.text)
    assert first_line in text
    assert last_line in text
    assert (
        restored.paragraphs[0]._p.find(qn("w:pPr")).find(qn("w:spacing")).get(qn("w:lineRule"))
        == "exact"
    )


def test_flow_lines_ignores_tab_stop_definitions_when_counting_table_tabs(tmp_path):
    """pPr/w:tabs 的制表位定义不是表格列分隔 tab，不能误跳过正文段落。"""
    from docx.oxml import OxmlElement

    from convert_tool.infrastructure.converters.fidelity.flow_lines import restore_flow_lines

    pdf = tmp_path / "tabstops.pdf"
    docx = tmp_path / "tabstops.docx"
    line = "Title body alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu"
    source = pymupdf.open()
    page = source.new_page(width=612, height=792)
    page.insert_text((72, 100), line, fontname="times-roman", fontsize=11)
    source.save(str(pdf))
    source.close()

    document = Document()
    document.sections[0].left_margin = Pt(72)
    paragraph = document.add_paragraph()
    ppr = paragraph._p.get_or_add_pPr()
    tabs = OxmlElement("w:tabs")
    for stop in (1000, 2000, 3000, 4000):
        tab = OxmlElement("w:tab")
        tab.set(qn("w:val"), "left")
        tab.set(qn("w:pos"), str(stop))
        tabs.append(tab)
    ppr.append(tabs)
    paragraph.add_run("Title")
    paragraph.add_run().add_tab()
    paragraph.add_run(line[len("Title ") :])
    document.save(str(docx))

    assert restore_flow_lines(docx, pdf) == 1
    restored = Document(str(docx))
    body = next(p for p in restored.paragraphs if p.text.strip())
    spacing = body._p.find(qn("w:pPr")).find(qn("w:spacing"))
    assert spacing.get(qn("w:lineRule")) == "exact"
    assert "alpha beta gamma delta" in body.text


def test_relax_constrained_indent_detects_pure_omml_formula_paragraph():
    """纯 OMML 段落没有 w:t，也要放宽大缩进，避免公式被挤成多行把整页顶开。"""
    from docx.oxml import OxmlElement
    from lxml import etree

    from convert_tool.infrastructure.converters.fidelity.flow_body import _relax_constrained_indent

    document = Document()
    paragraph = document.add_paragraph()
    ppr = paragraph._p.get_or_add_pPr()
    ind = OxmlElement("w:ind")
    ind.set(qn("w:left"), "2600")
    ind.set(qn("w:right"), "2600")
    ppr.append(ind)
    math_ns = "http://schemas.openxmlformats.org/officeDocument/2006/math"
    math = OxmlElement("m:oMath")
    run = etree.SubElement(math, f"{{{math_ns}}}r")
    text = etree.SubElement(run, f"{{{math_ns}}}t")
    text.text = "u_t=1/2 u_xx"
    paragraph._p.append(math)

    assert _relax_constrained_indent(paragraph._p) is True
    assert ind.get(qn("w:right")) == "-2500"


def test_flow_lines_collapses_consecutive_empty_section_breaks(tmp_path):
    """连续两个空分节符（中间仅隔空段）应合并，避免凭空多出空白页。"""
    from lxml import etree

    from convert_tool.infrastructure.converters.fidelity.flow_body import (
        _drop_spurious_section_breaks,
    )

    def make_section_break(document):
        paragraph = document.add_paragraph("")
        ppr = paragraph._p.get_or_add_pPr()
        sect = etree.SubElement(ppr, qn("w:sectPr"))
        sect_type = etree.SubElement(sect, qn("w:type"))
        sect_type.set(qn("w:val"), "nextPage")
        return paragraph

    document = Document()
    document.add_paragraph("第一页正文", style=None)
    make_section_break(document)
    document.add_paragraph("")
    make_section_break(document)
    document.add_paragraph("第二页正文")
    pages = [{"lines": [], "single_column": True}]
    math_lines = [{"compact": text} for text in ("∫f(x)dx", "E=mc2", "a≤b", "x=y")]
    assert _drop_spurious_section_breaks(document.element.body, pages, math_lines) >= 1
    sections = document.element.body.xpath("./w:p/w:pPr/w:sectPr")
    assert len(sections) == 2
    assert sections[0].find(qn("w:type")).get(qn("w:val")) == "continuous"
    assert sections[1].find(qn("w:type")).get(qn("w:val")) == "nextPage"


def test_toc_entry_skip_keeps_later_body_locked(tmp_path):
    """normalize_toc 拆出的目录条目不能被拿去匹配后文同名图注。"""
    import pymupdf
    from docx import Document

    from convert_tool.infrastructure.converters.docx_toc import normalize_toc
    from convert_tool.infrastructure.converters.fidelity.flow_lines import restore_flow_lines
    from convert_tool.infrastructure.converters.fidelity.flow_paragraph import _is_toc_entry

    toc_line = "Figure 1 chart " + "." * 100 + " 1"
    body_one = "Body paragraph one spans past the page center for single column detection."
    body_two = "Body paragraph two spans past the page center for single column detection."
    pdf_path = tmp_path / "toc_jump.pdf"
    pdf = pymupdf.open()
    page = pdf.new_page(width=595, height=800)
    page.insert_text((72, 80), toc_line)
    page = pdf.new_page(width=595, height=800)
    page.insert_text((72, 80), body_one)
    page = pdf.new_page(width=595, height=800)
    page.insert_text((72, 80), "Figure 1 chart")
    page.insert_text((72, 100), body_two)
    pdf.save(str(pdf_path))
    pdf.close()

    docx_path = tmp_path / "toc_jump.docx"
    document = Document()
    document.add_paragraph(toc_line)
    document.add_paragraph(body_one)
    document.add_paragraph("Figure 1 chart")
    document.add_paragraph(body_two)
    document.save(str(docx_path))
    assert normalize_toc(docx_path) == 1

    normalized = Document(str(docx_path))
    assert _is_toc_entry(normalized.paragraphs[0]._p)

    changed = restore_flow_lines(docx_path, pdf_path)
    # 目录条目跳过，后文 3 个正文/图注段仍应全部锁定，不能被目录条目一次跳到末页。
    assert changed == 3


def test_flow_lines_matching_does_not_jump_to_far_duplicate_line():
    from convert_tool.infrastructure.converters.fidelity.flow_match import _match_source_lines

    lines = [
        {"page": 0, "compact": "first body line", "by": 100.0, "size": 10.0},
        {"page": 0, "compact": "second body line", "by": 112.0, "size": 10.0},
    ]
    for index in range(280):
        page = 2 + index // 35
        lines.append(
            {
                "page": page,
                "compact": f"filler line {index}",
                "by": 100.0 + (index % 35) * 12.0,
                "size": 10.0,
            }
        )
    lines.append({"page": 10, "compact": "duplicate paragraph text", "by": 100.0, "size": 10.0})

    assert _match_source_lines("duplicate paragraph text", lines, 0) is None


def test_flow_lines_strips_page_numbers_into_word_footer(tmp_path):
    from convert_tool.infrastructure.converters.fidelity.flow_lines import restore_flow_lines

    pdf = tmp_path / "numbered.pdf"
    source = pymupdf.open()
    body_text = (
        "This body line is long enough to cross the page midpoint for single column flow handling."
    )
    for index in range(3):
        page = source.new_page(width=595, height=842)
        page.insert_text((72, 40), "REPORT HEADER", fontname="helv", fontsize=9)
        page.insert_text((72, 120), body_text, fontname="helv", fontsize=10)
        page.insert_text((290, 800), str(index + 1), fontname="helv", fontsize=9)
    source.save(str(pdf))
    source.close()

    docx_path = tmp_path / "numbered.docx"
    document = Document()
    for index in range(3):
        document.add_paragraph("REPORT HEADER")
        document.add_paragraph(body_text)
        document.add_paragraph(str(index + 1))
    document.save(str(docx_path))

    restore_flow_lines(docx_path, pdf)

    result = Document(str(docx_path))
    texts = [paragraph.text.strip() for paragraph in result.paragraphs if paragraph.text.strip()]
    assert texts.count("REPORT HEADER") == 3
    assert texts.count(body_text) == 3
    assert "1" not in texts and "2" not in texts and "3" not in texts
    footer_xml = "".join(paragraph._p.xml for paragraph in result.sections[0].footer.paragraphs)
    assert "PAGE" in footer_xml


def test_omml_paragraph_layout_normalizes_before_and_line_spacing():
    from docx import Document

    from convert_tool.infrastructure.converters.fidelity.flow_paragraph import (
        _layout_omml_paragraph,
    )

    document = Document()
    paragraph = document.add_paragraph("x")
    paragraph.paragraph_format.space_before = Pt(30)
    lines = [
        {"by": 100.0, "size": 10.0, "page": 0},
        {"by": 112.0, "size": 10.0, "page": 0},
    ]
    _layout_omml_paragraph(
        paragraph._p,
        lines,
        previous_line={"by": 90.0, "page": 0},
        previous_line_tw=None,
    )
    spacing = paragraph._p.find(qn("w:pPr")).find(qn("w:spacing"))
    assert spacing.get(qn("w:lineRule")) == "exact"
    assert int(spacing.get(qn("w:line"))) == 240
    assert int(spacing.get(qn("w:before"))) <= 200
    assert spacing.get(qn("w:after")) == "0"


def test_approx_match_omml_snapshots_only_matched_lines():
    """近似匹配结果必须冻结快照，不能把后续表格/页脚行一起带入行距计算。"""
    from convert_tool.infrastructure.converters.fidelity.flow_match import _approx_match_omml

    lines = [
        {"page": 0, "compact": "E=mc^2±2/x_i=y_1±3", "by": 100.0, "size": 11.0},
        {"page": 0, "compact": "T00T01", "by": 300.0, "size": 9.0},
        {"page": 0, "compact": "T10T11", "by": 340.0, "size": 9.0},
    ]
    matched = _approx_match_omml("E=mc2±2/xi=y1±3", lines, 0)
    assert matched is not None
    matched_lines, cursor = matched
    assert len(matched_lines) == 1
    assert cursor == 1


def test_omml_single_line_clamps_oversized_placement_spacing():
    """pdf2docx 用超大固定行高定位公式时，单行 OMML 应回落正常行高。"""
    from convert_tool.infrastructure.converters.fidelity.flow_paragraph import (
        _layout_omml_paragraph,
    )

    document = Document()
    paragraph = document.add_paragraph("x")
    spacing = paragraph._p.get_or_add_pPr().get_or_add_spacing()
    spacing.set(qn("w:line"), "3100")
    spacing.set(qn("w:lineRule"), "exact")
    _layout_omml_paragraph(
        paragraph._p,
        [{"by": 260.0, "size": 11.0, "page": 0}],
        previous_line=None,
        previous_line_tw=None,
    )
    assert spacing.get(qn("w:lineRule")) == "exact"
    assert int(spacing.get(qn("w:line"))) == 264


def test_flow_lines_reanchors_after_skipped_structured_paragraph(tmp_path):
    """前段因结构风险被跳过时，后段要按源前一行重算段前距，不能沿用绝对 before。"""
    from docx.oxml import OxmlElement

    from convert_tool.infrastructure.converters.fidelity.flow_lines import restore_flow_lines

    pdf_path = tmp_path / "anchor.pdf"
    pdf = pymupdf.open()
    page = pdf.new_page(width=595, height=842)
    page.insert_text(
        (72, 100),
        "First body line spans across the page for single column detection.",
        fontname="helv",
        fontsize=10,
    )
    page.insert_text(
        (72, 114),
        "Second skipped line spans across the page for single column detection.",
        fontname="helv",
        fontsize=10,
    )
    page.insert_text(
        (72, 128),
        "Third body line spans across the page for single column detection.",
        fontname="helv",
        fontsize=10,
    )
    pdf.save(str(pdf_path))
    pdf.close()

    docx_path = tmp_path / "anchor.docx"
    document = Document()
    document.sections[0].left_margin = Pt(72)
    document.sections[0].top_margin = Pt(72)
    document.add_paragraph("First body line spans across the page for single column detection.")
    skipped = document.add_paragraph()
    link = OxmlElement("w:hyperlink")
    run = OxmlElement("w:r")
    text = OxmlElement("w:t")
    text.text = "Second skipped line spans across the page for single column detection."
    run.append(text)
    link.append(run)
    skipped._p.append(link)
    third = document.add_paragraph(
        "Third body line spans across the page for single column detection."
    )
    third.paragraph_format.space_before = Pt(40)
    document.save(str(docx_path))

    assert restore_flow_lines(docx_path, pdf_path) == 2
    result = Document(str(docx_path))
    third_paragraph = next(
        paragraph for paragraph in result.paragraphs if paragraph.text.startswith("Third body")
    )
    spacing = third_paragraph._p.find(qn("w:pPr")).find(qn("w:spacing"))
    before = int(spacing.get(qn("w:before")))
    assert before <= 100


def test_source_space_flags_distinguishes_real_and_synthetic_gaps():
    from convert_tool.infrastructure.converters.fidelity.flow_source import _source_space_flags

    # 普通文本提取结果中的空格在没有字符坐标时仍按旧口径视为词空格。
    legacy = _source_space_flags({"text": "query Cell", "compact": "queryCell"})
    assert legacy == [False, False, False, False, False, True, False, False, False]

    # rawdict 几何标记：逐字形紧排的标识符内部没有真实词空格。
    geometric = _source_space_flags({"compact": "RANCLI", "space_before": [False] * 6})
    assert geometric == [False] * 6


def test_filter_existing_spaces_removes_synthetic_identifier_spaces():
    from convert_tool.infrastructure.converters.fidelity.flow_source import _filter_existing_spaces

    flags = [False] * len("queryCellpower")
    text, cursor = _filter_existing_spaces("q u e r y C e l l p o w e r", flags, 0)
    assert text == "queryCellpower"
    assert cursor == len("queryCellpower")

    real_flags = [False] * 5 + [True] + [False] * 4
    text, cursor = _filter_existing_spaces("query  Cell", real_flags, 0)
    assert text == "query Cell"
    assert cursor == len("queryCell")


def test_span_text_and_space_flags_uses_actual_space_chars():
    from convert_tool.infrastructure.converters.fidelity.flow_source import (
        _span_text_and_space_flags,
    )

    def char(c: str, x0: float, x1: float):
        return {"c": c, "bbox": (x0, 88.0, x1, 103.0)}

    span = {
        "size": 12.0,
        "text": "",
        "chars": [
            char("q", 72.0, 78.0),
            char("u", 78.05, 84.05),
            char(" ", 84.1, 87.1),
            char("C", 87.2, 93.2),
            char("e", 93.25, 99.25),
        ],
    }
    text, flags = _span_text_and_space_flags(span)
    assert text == "qu Ce"
    assert flags == [False, False, True, False]


def test_span_text_drops_pymupdf_synthetic_spaces():
    from convert_tool.infrastructure.converters.fidelity.flow_source import (
        _span_text_and_space_flags,
    )

    def char(c: str, x0: float, x1: float, synthetic: bool = False):
        return {"c": c, "bbox": (x0, 88.0, x1, 103.0), "synthetic": synthetic}

    span = {
        "size": 12.0,
        "text": "",
        "chars": [
            char("R", 187.5, 193.5),
            char(" ", 193.5, 196.5, synthetic=True),
            char("A", 196.5, 202.5),
            char(" ", 202.5, 205.5, synthetic=True),
            char("N", 205.5, 211.5),
        ],
    }
    text, flags = _span_text_and_space_flags(span)
    assert text == "RAN"
    assert flags == [False, False, False]


def test_line_compensation_keeps_cjk_code_line_full_width():
    from convert_tool.infrastructure.converters.pdf_fixed_layout import _line_compensation

    line = {
        "bbox": (65.0, 134.0, 153.0, 146.0),
        "spans": [
            {"text": "特定", "font": "SimSun", "size": 12.0, "bbox": (65.0, 134.0, 89.0, 146.0)},
            {
                "text": "RANCLI",
                "font": "SimSun",
                "size": 12.0,
                "bbox": (89.0, 134.0, 139.0, 146.0),
            },
        ],
    }
    tracking, scale = _line_compensation(line)
    assert scale == 0
    # 中文行里的纯 ASCII span 采用源 bbox 宽度 50pt，自然宽度 74pt，源行宽 88pt；
    # 14pt 总差额摊到 7 个字符间隙 = 2pt/间隙，共 40tw。
    assert tracking == 40


def test_line_compensation_uses_fullwidth_quote_span_bbox():
    from convert_tool.infrastructure.converters.pdf_fixed_layout import _line_compensation

    line = {
        "bbox": (65.0, 480.0, 143.0, 492.0),
        "spans": [
            {
                "text": "术语",
                "font": "FZSongS--GB1-5",
                "size": 12.0,
                "bbox": (65.0, 480.0, 89.0, 492.0),
            },
            {
                "text": "“",
                "font": "MS-Mincho",
                "size": 12.0,
                "bbox": (89.0, 480.0, 101.0, 492.0),
            },
            {
                "text": "包括",
                "font": "FZSongS--GB1-5",
                "size": 12.0,
                "bbox": (101.0, 480.0, 125.0, 492.0),
            },
            {
                "text": "”",
                "font": "MS-Mincho",
                "size": 12.0,
                "bbox": (125.0, 480.0, 137.0, 492.0),
            },
        ],
    }
    tracking, _scale = _line_compensation(line)
    # 自然宽度 2+1+2+1=6 个 12pt 全角字 =72pt，源行宽 78pt；6pt 总差额
    # 摊到 5 个字符间隙 = 1.2pt/间隙，共 24tw。
    assert tracking == round((78.0 - 72.0) / 5 * 20)


def test_line_compensation_skips_short_ascii_label_with_wide_bbox():
    from convert_tool.infrastructure.converters.pdf_fixed_layout import _line_compensation

    label = {
        "bbox": (0.0, 0.0, 58.7, 12.0),
        "spans": [
            {
                "text": "(51)Int.Cl.",
                "font": "Times-Roman",
                "size": 10.5,
                "bbox": (0.0, 0.0, 58.7, 12.0),
            }
        ],
    }
    # 字体度量只有约 44.3pt，和源 bbox 偏差 32%，属于替换字体异常，不补字距。
    assert _line_compensation(label) == (0, 0)

    marker = {
        "bbox": (0.0, 0.0, 31.7, 12.0),
        "spans": [
            {
                "text": "[0031]",
                "font": "Times-Roman",
                "size": 10.5,
                "bbox": (0.0, 0.0, 31.7, 12.0),
            }
        ],
    }
    # 段号度量偏差约 13%，仍按源宽度补正字距。
    tracking, _scale = _line_compensation(marker)
    assert tracking > 0

    digits = {
        "bbox": (0.0, 0.0, 13.0, 12.0),
        "spans": [
            {
                "text": "40",
                "font": "Times-Roman",
                "size": 10.5,
                "bbox": (0.0, 0.0, 13.0, 12.0),
            }
        ],
    }
    # 纯数字/符号行不做西文标签豁免，仍按源 bbox 补正字距。
    tracking, _scale = _line_compensation(digits)
    assert tracking > 0


def test_run_with_text_lifts_marker_and_skips_tracking():
    from docx.oxml import OxmlElement

    from convert_tool.infrastructure.converters.fidelity.flow_paragraph import _run_with_text

    rpr = OxmlElement("w:rPr")
    sz = OxmlElement("w:sz")
    sz.set(qn("w:val"), "21")
    rpr.append(sz)
    marker = _run_with_text("[0073]", -9, rpr)
    marker_rpr = marker.find(qn("w:rPr"))
    assert marker_rpr.find(qn("w:spacing")) is None
    assert marker_rpr.find(qn("w:position")).get(qn("w:val")) == "2"

    body = _run_with_text("正文", -9, rpr)
    body_rpr = body.find(qn("w:rPr"))
    assert body_rpr.find(qn("w:spacing")).get(qn("w:val")) == "-9"
    assert body_rpr.find(qn("w:position")) is None


def test_rewrite_paragraph_reduces_before_when_line_height_grows():
    from convert_tool.infrastructure.converters.fidelity.flow_paragraph import (
        _paragraph_runs,
        _rewrite_paragraph,
    )

    text = "段落首行没有可锚定的前一行时，按行高增量扣回段前距。"
    document = Document()
    paragraph = document.add_paragraph(text)
    ppr = paragraph._p.get_or_add_pPr()
    spacing = ppr.get_or_add_spacing()
    spacing.set(qn("w:line"), "300")
    spacing.set(qn("w:before"), "140")
    runs = _paragraph_runs(paragraph._p)
    assert runs is not None
    line = {
        "text": text,
        "compact": text,
        "x": 72.0,
        "by": 100.0,
        "size": 12.0,
        "page": 0,
    }
    _rewrite_paragraph(
        paragraph._p,
        runs,
        [line],
        [[line]],
        [(0, len(text))],
        [0],
    )
    new_spacing = paragraph._p.find(qn("w:pPr")).find(qn("w:spacing"))
    # 原行高 15pt、新行高 15pt 相同时不扣；这里原 line=300tw(15pt)、
    # 新 line 取 max(300, 12pt*20)=300，故段前距保持；改用更小原行高验证扣减。
    assert new_spacing.get(qn("w:line")) == "300"
    assert new_spacing.get(qn("w:before")) == "140"

    paragraph2 = document.add_paragraph(text)
    ppr2 = paragraph2._p.get_or_add_pPr()
    spacing2 = ppr2.get_or_add_spacing()
    spacing2.set(qn("w:line"), "240")
    spacing2.set(qn("w:before"), "140")
    runs2 = _paragraph_runs(paragraph2._p)
    assert runs2 is not None
    _rewrite_paragraph(
        paragraph2._p,
        runs2,
        [line],
        [[line]],
        [(0, len(text))],
        [0],
    )
    new_spacing2 = paragraph2._p.find(qn("w:pPr")).find(qn("w:spacing"))
    # line_tw 保持 max(240, 240)=240，与原文相同同样不扣；要触发增长需 size 更大。
    assert new_spacing2.get(qn("w:before")) == "140"

    paragraph3 = document.add_paragraph(text)
    ppr3 = paragraph3._p.get_or_add_pPr()
    spacing3 = ppr3.get_or_add_spacing()
    spacing3.set(qn("w:line"), "240")
    spacing3.set(qn("w:before"), "140")
    runs3 = _paragraph_runs(paragraph3._p)
    assert runs3 is not None
    large_line = dict(line, size=18.0)
    _rewrite_paragraph(
        paragraph3._p,
        runs3,
        [large_line],
        [[large_line]],
        [(0, len(text))],
        [0],
    )
    new_spacing3 = paragraph3._p.find(qn("w:pPr")).find(qn("w:spacing"))
    # line_tw=max(240,18*20=360)，增量 120tw，按 0.78 扣回 94tw：140-94=46。
    assert new_spacing3.get(qn("w:before")) == "46"


def test_normalize_header_page_numbers_tightens_spacing():
    from convert_tool.infrastructure.converters.fidelity.flow_tables import (
        _normalize_header_page_numbers,
    )

    document = Document()
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "说明书"
    run = table.cell(0, 1).paragraphs[0].add_run("2/9页")
    run.font.size = Pt(9)
    assert _normalize_header_page_numbers(document.element.body)
    spacing = run._r.find(qn("w:rPr")).find(qn("w:spacing"))
    assert spacing.get(qn("w:val")) == "-9"
    assert not _normalize_header_page_numbers(document.element.body)


def test_unwrap_spurious_label_table_restores_paragraph():
    from convert_tool.infrastructure.converters.fidelity.flow_tables import (
        _unwrap_spurious_label_tables,
    )

    document = Document()
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "说明书"
    table.cell(0, 1).text = "2/9页"
    table.cell(1, 0).text = "[0073]"
    body_text = "本实施例提供一种数字孪生环境工作状态的验证方法。"
    table.cell(1, 1).text = body_text
    continuation = "续行文字继续描述实施例的具体实现方式。"
    document.add_paragraph(continuation)
    all_lines = [{"compact": "[0073]" + body_text + continuation}]
    body = document.element.body
    assert _unwrap_spurious_label_tables(body, all_lines)
    tables = body.findall(qn("w:tbl"))
    assert len(tables) == 1
    assert len(tables[0].findall(qn("w:tr"))) == 1
    paragraphs = [p for p in body.iterchildren(qn("w:p"))]
    merged = paragraphs[0]
    assert "".join(merged.xpath(".//w:t/text()")) == "[0073]" + body_text + continuation
    assert len(paragraphs) == 1


def test_flow_lines_rewrites_prose_paragraph_with_internal_tabs(tmp_path):
    """含多个内部 tab 的长正文段不能被当成单行多列表格行跳过。"""
    from convert_tool.infrastructure.converters.fidelity.flow_lines import restore_flow_lines

    first = "A" * 24
    second = "B" * 24
    compact = first + second
    pdf_path = tmp_path / "prose_tabs.pdf"
    docx_path = tmp_path / "prose_tabs.docx"
    pdf = pymupdf.open()
    page = pdf.new_page(width=595, height=842)
    page.insert_text((65, 100), compact, fontname="helv", fontsize=10)
    pdf.save(str(pdf_path))
    pdf.close()

    document = Document()
    document.sections[0].left_margin = Pt(65)
    paragraph = document.add_paragraph()
    paragraph.add_run(first)
    paragraph.add_run().add_tab()
    paragraph.add_run().add_tab()
    paragraph.add_run(second)
    document.save(str(docx_path))

    assert restore_flow_lines(docx_path, pdf_path) == 1
    result = Document(str(docx_path))
    paragraph = result.paragraphs[-1]
    assert paragraph._p.find(qn("w:pPr")) is not None
    assert "".join(paragraph._p.xpath(".//w:t/text()")).replace("\t", "") == compact


def test_source_gap_offsets_records_following_span_x():
    from convert_tool.infrastructure.converters.fidelity.flow_source import _source_gap_offsets

    line = {
        "size": 12.0,
        "raw": {
            "spans": [
                {"text": "[0073]", "bbox": (65.2, 71.0, 96.9, 84.0), "size": 10.5},
                {"text": "本实施例中", "bbox": (112.4, 71.0, 172.4, 84.0), "size": 12.0},
            ]
        },
    }
    offsets = _source_gap_offsets(line)
    assert list(offsets) == [6]
    assert offsets[6] == 112.4


def test_wide_space_tracking_delta_compensates_ascii_space_conversion():
    from convert_tool.infrastructure.converters.fidelity.flow_paragraph import (
        _wide_space_tracking_delta,
    )

    line = {
        "size": 10.5,
        "raw": {
            "spans": [
                {"text": "(72)发明人 "},
                {"text": "李伟山"},
                {"text": "\u3000"},
                {"text": "小老鼠"},
                {"text": "\u3000"},
                {"text": "韦征"},
                {"text": "\u3000"},
                {"text": "郭向兵"},
                {"text": "\u3000"},
            ]
        },
    }
    assert _wide_space_tracking_delta(line, 22) == 21
    assert (
        _wide_space_tracking_delta({"size": 10.5, "raw": {"spans": [{"text": "普通行"}]}}, 22) == 0
    )


def test_ensure_source_gap_tab_stops_inserts_once_and_preserves_existing():
    from docx.oxml import OxmlElement

    from convert_tool.infrastructure.converters.fidelity.flow_paragraph import (
        _ensure_source_gap_tab_stops,
    )

    ppr = OxmlElement("w:pPr")
    spacing = OxmlElement("w:spacing")
    ppr.append(spacing)
    _ensure_source_gap_tab_stops(ppr, [981, 981, 0])
    tags = [child.tag.split("}")[-1] for child in ppr]
    assert tags.index("tabs") < tags.index("spacing")
    tab = ppr.find(qn("w:tabs")).find(qn("w:tab"))
    assert tab.get(qn("w:pos")) == "981"

    existing = OxmlElement("w:pPr")
    original_tabs = OxmlElement("w:tabs")
    original_tab = OxmlElement("w:tab")
    original_tab.set(qn("w:pos"), "690")
    original_tabs.append(original_tab)
    existing.append(original_tabs)
    _ensure_source_gap_tab_stops(existing, [981])
    assert [t.get(qn("w:pos")) for t in existing.find(qn("w:tabs")).findall(qn("w:tab"))] == ["690"]


def test_segment_xml_allows_short_two_cjk_label_tracking():
    from convert_tool.infrastructure.converters.pdf_fixed_layout import _segment_xml

    label = {"text": "亿吨", "size": 6.107, "flags": 4}
    xml = _segment_xml(label, "亿吨", "SimSun", tracking=56)
    assert 'w:spacing w:val="56"' in xml

    long_label = {"text": "亿吨级", "size": 6.107, "flags": 4}
    clamped = _segment_xml(long_label, "亿吨级", "SimSun", tracking=100)
    assert 'w:spacing w:val="24"' in clamped
