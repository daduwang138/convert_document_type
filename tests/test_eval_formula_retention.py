"""公式保留率专项指标：候选识别、签名覆盖与 OMML 可编辑判定。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

pymupdf = pytest.importorskip("pymupdf")

from convert_tool.infrastructure.converters.omml import latex_to_omml  # noqa: E402
from tools.eval_formula_retention import (  # noqa: E402
    bigram_coverage,
    bigrams,
    docx_formula_parts,
    evaluate,
    formula_lines,
    is_formula_line,
    signature,
)


def test_signature_and_coverage_basics():
    assert signature("U = (h, hu, hv)T : h ≥0,") == "uhhuhvth0"
    assert bigrams("abc") == {"ab", "bc"}
    assert bigram_coverage("abcd", bigrams("xabcdy")) == 1.0
    assert bigram_coverage("abcd", bigrams("wxyz")) == 0.0


def test_is_formula_line_requires_math_evidence():
    assert is_formula_line("∂tU + ∂xF(U) + ∂yG(U) = S(U, ∇z),", 0.0)
    assert is_formula_line("u = 0,", 0.5)  # 数学字体占比 ≥35%
    assert not is_formula_line("This paragraph explains the method.", 0.0)
    assert not is_formula_line("公式行不应计入", 1.0)


def _formula_pdf(path: Path) -> Path:
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    # 行距放大到远超行高，确保 pdf2docx 把它们落成独立段落（否则末行正文会与公式并段）。
    page.insert_text((72, 100), "Introduction paragraph in English.", fontsize=11)
    page.insert_text((72, 300), "E = mc^2 ± 2 / x_i = y_1 ± 3", fontsize=12)
    page.insert_text((72, 500), "Conclusion paragraph in English.", fontsize=11)
    document.save(str(path))
    document.close()
    return path


def test_formula_lines_detects_formula_and_skips_prose(tmp_path):
    pdf = _formula_pdf(tmp_path / "formula.pdf")
    lines = formula_lines(pdf)
    texts = [line["text"] for line in lines]
    assert any("E = mc^2" in text for text in texts)
    assert not any("Introduction paragraph" in text for text in texts)
    assert all(len(line["signature"]) >= 4 for line in lines)
    assert all(line["kind"] == "display" for line in lines)


def test_formula_lines_marks_mixed_prose_as_inline(tmp_path):
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 100), "We have x^2 + y^2 ± z^2 and", fontsize=12)
    document.save(str(tmp_path / "mixed.pdf"))
    document.close()
    lines = formula_lines(tmp_path / "mixed.pdf")
    assert len(lines) == 1
    assert lines[0]["kind"] == "inline"


def test_docx_formula_parts_extracts_omml_objects(tmp_path):
    from docx import Document

    path = tmp_path / "omml.docx"
    document = Document()
    paragraph = document.add_paragraph("before ")
    paragraph._p.append(latex_to_omml(r"E = mc^{2} + \frac{a}{b}"))
    document.save(str(path))

    full_signature, omml_signatures = docx_formula_parts(path)
    assert "before" in full_signature
    assert len(omml_signatures) == 1
    assert "emc2ab" in omml_signatures[0]


def test_docx_formula_parts_unescapes_xml_entities(tmp_path):
    """XML 实体 &gt;/&lt;/&amp; 不能把 gt/lt/amp 混进公式签名。"""
    from docx import Document

    path = tmp_path / "escaped.docx"
    document = Document()
    paragraph = document.add_paragraph("before ")
    paragraph._p.append(latex_to_omml(r"z := M_{0} > 0"))
    document.save(str(path))

    full_signature, omml_signatures = docx_formula_parts(path)
    assert len(omml_signatures) == 1
    assert omml_signatures[0] == "zm00"
    assert "gt" not in omml_signatures[0]
    assert "before" in full_signature


def test_evaluate_end_to_end_reports_editable_formula(tmp_path):
    pdf = _formula_pdf(tmp_path / "formula.pdf")
    row = evaluate(pdf, tmp_path, max_pages=2)
    assert row["status"] == "ok", row
    assert row["formula_lines"] >= 1
    assert row["retention"] == 1.0
    assert row["editable"] >= 1
    assert row["editable_rate"] == 1.0
    assert row["evaluable_lines"] >= 1
    assert row["editable_evaluable_rate"] == 1.0
    assert row["display_lines"] >= 1
    assert row["display_editable_rate"] == 1.0
    assert row["inline_lines"] == 0
    assert row["short_math_lines"] == 0
