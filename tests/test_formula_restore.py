"""公式 OMML 还原的结构覆盖测试。"""

import zipfile

from docx import Document
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls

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
