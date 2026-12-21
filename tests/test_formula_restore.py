"""公式 OMML 还原的结构覆盖测试。"""

import zipfile

from docx import Document
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls
from docx.shared import Pt

from convert_tool.infrastructure.converters.docx_layout_fidelity import (
    restore_formulas,
    restore_formulas_fixed_layout,
)


def test_restore_formulas_inside_table_cells(tmp_path) -> None:
    path = tmp_path / "table-formula.docx"
    document = Document()
    table = document.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "α² + β² = γ²"
    document.save(path)

    changed = restore_formulas(path)

    assert changed == 1
    with zipfile.ZipFile(path) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert "<m:oMath" in xml or "oMath>" in xml


def _append_textbox_formula(document, text: str) -> None:
    xml = (
        f"<w:txbxContent {nsdecls('w')}>"
        '<w:p><w:pPr><w:spacing w:before="120"/></w:pPr>'
        f"<w:r><w:t>{text}</w:t></w:r></w:p>"
        "</w:txbxContent>"
    )
    document.element.body.append(parse_xml(xml))


def test_restore_formulas_fixed_layout_only_safe_textbox_formulas(tmp_path) -> None:
    path = tmp_path / "fixed-formula.docx"
    document = Document()
    document.add_paragraph("正文 α² + β² = γ² 不参与固定版式转换")
    _append_textbox_formula(document, "α² + β² = γ²")
    _append_textbox_formula(document, "Let α² + β² = γ² since all values hold")
    document.save(path)

    changed = restore_formulas_fixed_layout(path)

    assert changed == 1
    with zipfile.ZipFile(path) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert xml.count("<m:oMath") + xml.count(":oMath") >= 1
    # 文本框段落的 pPr（定位/行距/缩进）必须保留
    assert 'w:before="120"' in xml
    # 正文段落不由固定版式函数处理
    document = Document(path)
    assert "正文 α² + β² = γ² 不参与固定版式转换" in document.paragraphs[0].text


def test_restore_formulas_fixed_layout_uses_math_font_ratio(tmp_path) -> None:
    path = tmp_path / "fixed-math-font.docx"
    document = Document()
    xml = (
        f"<w:txbxContent {nsdecls('w')}>"
        "<w:p><w:r><w:rPr>"
        '<w:rFonts w:ascii="Cambria Math" w:hAnsi="Cambria Math"/>'
        "</w:rPr><w:t>s(q)e3 = q</w:t></w:r></w:p>"
        "</w:txbxContent>"
    )
    document.element.body.append(parse_xml(xml))
    document.save(path)

    assert restore_formulas_fixed_layout(path) == 1


def test_restore_formulas_fixed_layout_skips_long_mixed_text(tmp_path) -> None:
    path = tmp_path / "fixed-prose.docx"
    document = Document()
    _append_textbox_formula(
        document,
        "Since α² + β² = γ² one has a long winding sentence that should stay as text",
    )
    document.save(path)

    assert restore_formulas_fixed_layout(path) == 0


def test_restore_formulas_fixed_layout_rebuilds_baseline_scripts(tmp_path) -> None:
    path = tmp_path / "fixed-scripts.docx"
    document = Document()
    font = '<w:rFonts w:ascii="Cambria Math" w:hAnsi="Cambria Math"/>'
    xml = (
        f"<w:txbxContent {nsdecls('w')}>"
        '<w:p><w:pPr><w:spacing w:line="240"/></w:pPr>'
        f"<w:r><w:rPr>{font}</w:rPr><w:t>e</w:t></w:r>"
        f'<w:r><w:rPr>{font}<w:position w:val="8"/><w:sz w:val="12"/></w:rPr>'
        "<w:t>j</w:t></w:r>"
        f'<w:r><w:rPr>{font}</w:rPr><w:t xml:space="preserve"> + x</w:t></w:r>'
        f'<w:r><w:rPr>{font}<w:position w:val="-4"/><w:sz w:val="12"/></w:rPr>'
        "<w:t>i</w:t></w:r>"
        f'<w:r><w:rPr>{font}</w:rPr><w:t xml:space="preserve"> = </w:t></w:r>'
        f'<w:r><w:rPr>{font}<w:position w:val="9"/><w:sz w:val="12"/></w:rPr>'
        "<w:t>1</w:t></w:r>"
        "</w:p></w:txbxContent>"
    )
    document.element.body.append(parse_xml(xml))
    document.save(path)

    assert restore_formulas_fixed_layout(path) == 1
    with zipfile.ZipFile(path) as archive:
        xml_out = archive.read("word/document.xml").decode("utf-8")
    # e 的上标 j、x 的下标 i 必须重建为结构；= 后面的抬高数字不硬挂成 =^{1}
    assert xml_out.count("<m:sSup") == 1
    assert xml_out.count("<m:sSub") == 1
    assert 'w:line="240"' in xml_out


def _write_symbol_formula_pdf(path, text: str) -> None:
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    pymupdf = load_pymupdf()
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), text, fontname="symb", fontsize=11)
    document.save(str(path))
    document.close()


def test_restore_formulas_fixed_layout_matches_source_pdf_formula_signature(
    tmp_path,
) -> None:
    pdf = tmp_path / "source.pdf"
    _write_symbol_formula_pdf(pdf, "t > 0, xy")
    path = tmp_path / "fixed-source-formula.docx"
    document = Document()
    xml = (
        f"<w:txbxContent {nsdecls('w')}>"
        "<w:p><w:r><w:rPr>"
        '<w:rFonts w:ascii="Times New Roman" w:hAnsi="Times New Roman"/>'
        '</w:rPr><w:t xml:space="preserve">t &gt; 0, xy</w:t></w:r></w:p>'
        "</w:txbxContent>"
    )
    document.element.body.append(parse_xml(xml))
    document.save(path)

    # 固定版式把数学字体映射成 Times，单靠 DOCX 认不出；源 PDF 签名匹配后能转。
    assert restore_formulas_fixed_layout(path) == 0
    assert restore_formulas_fixed_layout(path, source_pdf=pdf) == 1
    with zipfile.ZipFile(path) as archive:
        xml_out = archive.read("word/document.xml").decode("utf-8")
    assert "<m:oMath" in xml_out


def test_restore_formulas_fixed_layout_source_match_rejects_connector_words(
    tmp_path,
) -> None:
    from convert_tool.infrastructure.converters.fidelity.docx_formula_fixed import (
        _pdf_formula_line_keys,
    )

    pdf = tmp_path / "source-prose.pdf"
    _write_symbol_formula_pdf(pdf, "t > 0 with xy")
    assert _pdf_formula_line_keys(pdf) == set()
    path = tmp_path / "fixed-source-prose.docx"
    document = Document()
    _append_textbox_formula(document, "t > 0 with xy")
    document.save(path)

    # 连接词行不能整行转成公式段；行内只处理源数学字体片段，正文词保留。
    assert restore_formulas_fixed_layout(path, source_pdf=pdf) == 1
    with zipfile.ZipFile(path) as archive:
        xml_out = archive.read("word/document.xml").decode("utf-8")
    assert "<m:oMathPara" not in xml_out
    assert "with xy" in xml_out


def _write_mixed_symbol_pdf(path, prefix: str, formula: str, suffix: str) -> None:
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    pymupdf = load_pymupdf()
    document = pymupdf.open()
    page = document.new_page()
    x = 72.0
    y = 72.0
    for chunk, font in ((prefix, "tiro"), (formula, "symb"), (suffix, "tiro")):
        if not chunk:
            continue
        page.insert_text((x, y), chunk, fontname=font, fontsize=11)
        x += pymupdf.get_text_length(chunk, fontname=font, fontsize=11)
    document.save(str(path))
    document.close()


def test_restore_formulas_fixed_layout_inline_formula_from_source_pdf(
    tmp_path,
) -> None:
    pdf = tmp_path / "mixed.pdf"
    _write_mixed_symbol_pdf(pdf, "We have ", "x > 0", " here.")
    path = tmp_path / "fixed-inline.docx"
    document = Document()
    xml = (
        f"<w:txbxContent {nsdecls('w')}>"
        '<w:p><w:pPr><w:spacing w:line="240"/></w:pPr>'
        '<w:r><w:rPr><w:rFonts w:ascii="Times New Roman"/></w:rPr>'
        '<w:t xml:space="preserve">We have x &gt; 0 here.</w:t></w:r>'
        "</w:p></w:txbxContent>"
    )
    document.element.body.append(parse_xml(xml))
    document.save(path)

    # 没有源 PDF 证据时不猜行内公式；有源数学字体掩码后才局部转 OMML。
    assert restore_formulas_fixed_layout(path) == 0
    assert restore_formulas_fixed_layout(path, source_pdf=pdf) == 1
    with zipfile.ZipFile(path) as archive:
        xml_out = archive.read("word/document.xml").decode("utf-8")
    assert "<m:oMath>" in xml_out or "<m:oMath " in xml_out
    assert "<m:oMathPara" not in xml_out
    assert "We have " in xml_out and " here." in xml_out
    assert 'w:line="240"' in xml_out


def test_restore_formulas_fixed_layout_inline_skips_overlapping_pdf_fragments(
    tmp_path,
) -> None:
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    pymupdf = load_pymupdf()
    pdf = tmp_path / "fragmented.pdf"
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "We have x > 0 here.", fontname="tiro", fontsize=11)
    page.insert_text((100, 78), "2x, with y > 0 here.", fontname="symb", fontsize=11)
    document.save(str(pdf))
    document.close()

    path = tmp_path / "fixed-fragment.docx"
    doc = Document()
    _append_textbox_formula(doc, "2x, with y &gt; 0 here.")
    doc.save(path)
    # 上下标把同一行拆成两个重叠 PDF 行：任何一段都不做行内转换，避免丢分子分母。
    assert restore_formulas_fixed_layout(path, source_pdf=pdf) == 0


def test_pdf_formula_line_evidence_ignores_tiny_overlap_between_text_lines(
    tmp_path, monkeypatch
) -> None:
    from convert_tool.infrastructure import pymupdf_compat

    class FakePage:
        def get_text(self, _mode):
            return {
                "blocks": [
                    {
                        "type": 0,
                        "lines": [
                            {
                                "bbox": (72.0, 642.9, 152.2, 658.7),
                                "spans": [
                                    {
                                        "text": "signs in ∂tu = 1",
                                        "font": "LMMathItalic10-Regular",
                                    }
                                ],
                            },
                            {
                                "bbox": (147.9, 642.9, 521.9, 660.9),
                                "spans": [
                                    {"text": "We have ", "font": "LMRoman10-Regular"},
                                    {"text": "x > 0", "font": "LMMathItalic10-Regular"},
                                    {"text": " here.", "font": "LMRoman10-Regular"},
                                ],
                            },
                        ],
                    }
                ]
            }

    class FakeDocument:
        def __iter__(self):
            return iter([FakePage()])

        def close(self):
            pass

    class FakePymupdf:
        def open(self, _path):
            return FakeDocument()

    monkeypatch.setattr(pymupdf_compat, "load_pymupdf", lambda: FakePymupdf())
    pdf = tmp_path / "source.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")
    path = tmp_path / "fixed-touch.docx"
    document = Document()
    _append_textbox_formula(document, "We have x &gt; 0 here.")
    document.save(path)
    # 正常文本行只在行尾横向轻擦 4.3pt：不应被当成拆行碎片跳过行内转换。
    assert restore_formulas_fixed_layout(path, source_pdf=pdf) == 1


def test_inline_math_spans_joins_leading_term_before_balanced_brace() -> None:
    from convert_tool.infrastructure.converters.fidelity.docx_formula_fixed import (
        _fixed_inline_fragment_ok,
    )
    from convert_tool.infrastructure.converters.fidelity.docx_formula_text import _inline_math_spans

    line = (
        "bounds at scale min{1, (R/n + 1/(nδ2))1/2} under a fourth-moment nondegeneracy condition"
    )
    fragments = [line[start:end] for start, end in _inline_math_spans(line)]
    assert fragments == ["min{1, (R/n + 1/(nδ2))1/2}"]
    assert _fixed_inline_fragment_ok(fragments[0], 0.42)


def test_pdf_formula_evidence_blocks_only_overlapping_span_on_long_line(
    tmp_path, monkeypatch
) -> None:
    from convert_tool.infrastructure import pymupdf_compat
    from convert_tool.infrastructure.converters.fidelity.docx_formula_fixed import (
        _pdf_formula_line_evidence,
    )

    long_text = "R/n for t ≤1. Multiplication by c−1"
    long_spans = [
        ("R/n ", "CMMI10", (100.0, 100.0, 120.0, 112.0)),
        ("for ", "CMR10", (120.0, 100.0, 136.0, 112.0)),
        ("t ≤1. ", "CMMI10", (136.0, 100.0, 158.0, 112.0)),
        ("Multiplication by ", "CMR10", (158.0, 100.0, 235.0, 112.0)),
        ("c−1", "CMMI10", (235.0, 100.0, 255.0, 112.0)),
    ]

    class FakePage:
        def get_text(self, _mode):
            return {
                "blocks": [
                    {
                        "type": 0,
                        "lines": [
                            {
                                "bbox": (100.0, 100.0, 255.0, 112.0),
                                "spans": [
                                    {"text": text, "font": font, "bbox": bbox}
                                    for text, font, bbox in long_spans
                                ],
                            },
                            {
                                "bbox": (235.5, 104.0, 240.5, 113.0),
                                "spans": [
                                    {
                                        "text": "n",
                                        "font": "CMMI8",
                                        "bbox": (235.5, 104.0, 240.5, 113.0),
                                    }
                                ],
                            },
                        ],
                    }
                ]
            }

    class FakeDocument:
        def __iter__(self):
            return iter([FakePage()])

        def close(self):
            pass

    class FakePymupdf:
        def open(self, _path):
            return FakeDocument()

    monkeypatch.setattr(pymupdf_compat, "load_pymupdf", lambda: FakePymupdf())
    pdf = tmp_path / "long-overlap.pdf"
    pdf.write_bytes(b"%PDF-1.4\n")

    _keys, masks, blocked = _pdf_formula_line_evidence(pdf)
    assert long_text in masks
    assert sum(blocked[long_text]) == 3
    assert all(blocked[long_text][index] for index in range(32, 35))
    assert not any(blocked[long_text][index] for index in range(0, 12))

    path = tmp_path / "fixed-partial-block.docx"
    document = Document()
    _append_textbox_formula(document, long_text)
    document.save(path)
    assert restore_formulas_fixed_layout(path, source_pdf=pdf) == 1
    with zipfile.ZipFile(path) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert xml.count("<m:oMath>") + xml.count("<m:oMath ") == 2
    assert "Multiplication by c" in xml


def test_restore_formulas_fixed_layout_inline_rejects_glued_prose_word(
    tmp_path,
) -> None:
    pdf = tmp_path / "glued.pdf"
    _write_mixed_symbol_pdf(pdf, "We have ", "|v| < ∞", "for here.")
    path = tmp_path / "fixed-glued.docx"
    document = Document()
    _append_textbox_formula(document, "We have |v| &lt; ∞for here.")
    document.save(path)

    assert restore_formulas_fixed_layout(path, source_pdf=pdf) == 0


def test_restore_formulas_fixed_layout_inline_keeps_baseline_scripts(
    tmp_path,
) -> None:
    pdf = tmp_path / "mixed-script.pdf"
    _write_mixed_symbol_pdf(pdf, "We have ", "x2 > 0", " here.")
    path = tmp_path / "fixed-inline-script.docx"
    document = Document()
    xml = (
        f"<w:txbxContent {nsdecls('w')}>"
        '<w:p><w:r><w:t xml:space="preserve">We have x</w:t></w:r>'
        '<w:r><w:rPr><w:position w:val="8"/><w:sz w:val="12"/></w:rPr>'
        "<w:t>2</w:t></w:r>"
        '<w:r><w:t xml:space="preserve"> &gt; 0 here.</w:t></w:r>'
        "</w:p></w:txbxContent>"
    )
    document.element.body.append(parse_xml(xml))
    document.save(path)

    assert restore_formulas_fixed_layout(path, source_pdf=pdf) == 1
    with zipfile.ZipFile(path) as archive:
        xml_out = archive.read("word/document.xml").decode("utf-8")
    assert "<m:sSup" in xml_out


def test_restore_formulas_splits_inline_math_from_english_prose(tmp_path) -> None:
    """夹数学符号的英文叙述段只拆行内公式，正文仍保留为普通文本。"""
    path = tmp_path / "inline-prose.docx"
    document = Document()
    document.add_paragraph("The derivative ∂f/∂x is computed in section 2.")
    document.save(path)

    assert restore_formulas(path) == 1
    with zipfile.ZipFile(path) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert "<m:oMath" in xml
    assert "The derivative" in xml and "is computed in section 2." in xml
    paragraph = Document(path).paragraphs[0]
    assert paragraph.text == "The derivative  is computed in section 2."
    # 不能把整段英文当成一个公式段落替换。
    assert xml.count("<m:oMath>") == 1


def test_restore_formulas_extracts_multiple_inline_fragments(tmp_path) -> None:
    path = tmp_path / "two-inline.docx"
    document = Document()
    document.add_paragraph("We use E = mc^2 and x_i ≥ 1 here.")
    document.save(path)

    assert restore_formulas(path) == 2
    with zipfile.ZipFile(path) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert xml.count("<m:oMath>") == 2
    assert "We use" in xml and "and" in xml and "here." in xml
    assert Document(path).paragraphs[0].text == "We use  and  here."


def test_restore_formulas_leaves_prose_math_symbol_unsplit_when_no_fragment(tmp_path) -> None:
    """正文提到数学符号但没有可安全切出的公式片段时，整段保持原样。"""
    path = tmp_path / "prose-symbol.docx"
    document = Document()
    document.add_paragraph("Section 1 = intro mentions the symbol ∂ in prose.")
    document.save(path)

    assert restore_formulas(path) == 0
    with zipfile.ZipFile(path) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert "<m:oMath" not in xml


def test_restore_formulas_prose_does_not_convert_urls_or_percentages(tmp_path) -> None:
    path = tmp_path / "no-false-positive.docx"
    document = Document()
    document.add_paragraph("See http://www.example.com/a/b for the 12.5% value only.")
    document.save(path)

    assert restore_formulas(path) == 0
    with zipfile.ZipFile(path) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert "<m:oMath" not in xml


def test_restore_formulas_prose_keeps_paragraph_properties(tmp_path) -> None:
    path = tmp_path / "inline-ppr.docx"
    document = Document()
    paragraph = document.add_paragraph("Here α² + β² = γ² in prose text.")
    paragraph.paragraph_format.left_indent = Pt(18)
    document.save(path)

    assert restore_formulas(path) == 1
    with zipfile.ZipFile(path) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert 'w:left="360"' in xml
    assert "Here" in xml and "in prose text." in xml


def test_restore_formulas_prose_skips_paragraph_with_hyperlink(tmp_path) -> None:
    """含超链接/图片的段落不重建 run，避免行内公式替换把非文字节点删掉。"""
    path = tmp_path / "inline-link.docx"
    document = Document()
    xml = (
        f"<w:p {nsdecls('w')}>"
        "<w:r><w:t>See </w:t></w:r>"
        '<w:hyperlink w:anchor="formula"><w:r><w:t>α² + β² = γ²</w:t></w:r></w:hyperlink>'
        "<w:r><w:t> in prose text.</w:t></w:r></w:p>"
    )
    document.element.body.append(parse_xml(xml))
    document.save(path)

    assert restore_formulas(path) == 0
    with zipfile.ZipFile(path) as archive:
        saved = archive.read("word/document.xml").decode("utf-8")
    assert "<m:oMath" not in saved
    assert "w:hyperlink" in saved


def _write_chinese_math_pdf(path) -> None:
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    pymupdf = load_pymupdf()
    document = pymupdf.open()
    page = document.new_page()
    x = 72.0
    for chunk, font in (
        ("其中", "china-s"),
        ("x > 0", "symb"),
        ("成立，且", "china-s"),
        ("E = mc^2", "symb"),
        ("。", "china-s"),
    ):
        page.insert_text((x, 72), chunk, fontname=font, fontsize=11)
        x += pymupdf.get_text_length(chunk, fontname=font, fontsize=11)
    document.save(str(path))
    document.close()


def test_restore_formulas_splits_inline_math_between_chinese_without_spaces(tmp_path) -> None:
    """中文正文无空格夹公式时只拆行内公式，不能把整句当公式。"""
    path = tmp_path / "cn-inline-prose.docx"
    document = Document()
    document.add_paragraph("其中x > 0成立，且E = mc^2。")
    document.save(path)

    assert restore_formulas(path) == 2
    with zipfile.ZipFile(path) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert xml.count("<m:oMath") == 2
    assert "其中" in xml and "成立，且" in xml
    assert Document(path).paragraphs[0].text == "其中成立，且。"


def test_restore_formulas_fixed_layout_chinese_inline_formula(tmp_path) -> None:
    """固定版式文本框里中文与公式紧邻时保留中文并转换为行内 OMML。"""
    pdf = tmp_path / "cn-mixed.pdf"
    _write_chinese_math_pdf(pdf)
    path = tmp_path / "fixed-cn-inline.docx"
    document = Document()
    xml = (
        f"<w:txbxContent {nsdecls('w')}>"
        "<w:p><w:r><w:t>其中x &gt; 0成立，且E = mc^2。</w:t></w:r></w:p>"
        "</w:txbxContent>"
    )
    document.element.body.append(parse_xml(xml))
    document.save(path)

    assert restore_formulas_fixed_layout(path, source_pdf=pdf) == 1
    with zipfile.ZipFile(path) as archive:
        xml_out = archive.read("word/document.xml").decode("utf-8")
    assert xml_out.count("<m:oMath") == 2
    assert "其中" in xml_out and "成立，且" in xml_out


def test_restore_formulas_fixed_layout_reuses_cached_pdf_blocks(tmp_path) -> None:
    """固定版式与公式还原共用一次 PDF 文本提取，结果应与独立提取一致。"""
    from convert_tool.infrastructure.converters.pdf_fixed_layout import build_fixed_layout

    pdf = tmp_path / "mixed.pdf"
    _write_mixed_symbol_pdf(pdf, "We use ", "x > 0", " here.")
    cached_docx = tmp_path / "cached.docx"
    plain_docx = tmp_path / "plain.docx"
    cache: dict[int, list[dict]] = {}
    build_fixed_layout(pdf, cached_docx, text_cache=cache)
    build_fixed_layout(pdf, plain_docx)
    assert cache

    cached_changed = restore_formulas_fixed_layout(
        cached_docx, source_pdf=pdf, pdf_text_cache=cache
    )
    plain_changed = restore_formulas_fixed_layout(plain_docx, source_pdf=pdf)
    assert cached_changed == plain_changed
    with zipfile.ZipFile(cached_docx) as archive:
        cached_xml = archive.read("word/document.xml").decode("utf-8")
    with zipfile.ZipFile(plain_docx) as archive:
        plain_xml = archive.read("word/document.xml").decode("utf-8")
    assert cached_xml.count("<m:oMath") == plain_xml.count("<m:oMath")


def test_inline_math_spans_recognizes_bars_parallel_and_projection_ratios() -> None:
    """绝对值/范数竖线、∥ 符号与 /( 连写分母应识别为行内公式，不吞正文。"""
    from convert_tool.infrastructure.converters.fidelity.docx_formula_text import _inline_math_spans

    line = "i |ui|mj ≤1 if ∥u∥= 1. H¨older’s"
    spans = [line[start:end] for start, end in _inline_math_spans(line)]
    assert spans == ["i |ui|mj ≤1", "∥u∥= 1"]

    projection = "to the centered projection form gives Qk2/(s −k)4 ≤16Q/s2 in the stated range."
    fragments = [projection[start:end] for start, end in _inline_math_spans(projection)]
    assert fragments == ["Qk2/(s −k)4 ≤16Q/s2"]

    norm = "|u| | ˆ︁Fz(u)| du are"
    fragments = [norm[start:end] for start, end in _inline_math_spans(norm)]
    assert fragments == ["|u| | ˆ︁Fz(u)| du"]


def test_inline_math_spans_keeps_short_variables_but_rejects_prose_connectors() -> None:
    from convert_tool.infrastructure.converters.fidelity.docx_formula_text import _inline_math_spans

    line = "Also cn −1 = m + OP(t2), c′"
    fragments = [line[start:end] for start, end in _inline_math_spans(line)]
    assert fragments == ["cn −1 = m + OP(t2)", "c′"]

    prose = "set x > 0 if y > 0 then z > 0"
    fragments = [prose[start:end] for start, end in _inline_math_spans(prose)]
    assert "if" not in " ".join(fragments)
    assert "then" not in " ".join(fragments)


def test_inline_math_spans_mixed_identifier_parentheses_fixed_only() -> None:
    """固定版式放行 sRFr(UL) 这类带括号混合大小写标识符，流式叙述保持保守。"""
    from convert_tool.infrastructure.converters.fidelity.docx_formula_text import (
        _inline_math_spans,
        _is_inline_math_token,
    )

    line = "sRFr(UL) −sLFr(UR) + sLsR(UR −UL)"
    fixed = [
        line[start:end] for start, end in _inline_math_spans(line, allow_mixed_identifiers=True)
    ]
    assert fixed == [line]

    stream = [line[start:end] for start, end in _inline_math_spans(line)]
    assert stream == ["−UL)"]

    assert _is_inline_math_token("(GitHub)") is None
    assert _is_inline_math_token("(GitHub)", allow_mixed_identifiers=True) == "anchor"


def test_inline_math_spans_merges_leading_comma_variable_list() -> None:
    """逗号分隔的前导变量链应并入后续数学锚点，避免漏转单独变量 h。"""
    from convert_tool.infrastructure.converters.fidelity.docx_formula_text import _inline_math_spans

    line = "independent copies of M1/2Y . Assume that, for some h, Q ≥1,"
    fragments = [
        line[start:end] for start, end in _inline_math_spans(line, allow_mixed_identifiers=True)
    ]
    assert fragments == ["M1/2Y", "h, Q ≥1"]
