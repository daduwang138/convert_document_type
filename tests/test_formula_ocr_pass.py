"""公式 OCR 兜底 pass：签名匹配、覆盖率校验与 OMML 替换。"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

pymupdf = pytest.importorskip("pymupdf")
docx = pytest.importorskip("docx")

from docx import Document  # noqa: E402

from convert_tool.infrastructure.converters.docx_layout_fidelity import (  # noqa: E402
    restore_formulas_ocr,
)
from convert_tool.infrastructure.converters.fidelity import docx_formula_ocr  # noqa: E402
from convert_tool.infrastructure.converters.fidelity.docx_formula_ocr import (  # noqa: E402
    _normalize_recognized_latex,
    _ocr_latex_acceptable,
)


def _force_ocr(monkeypatch) -> None:
    """禁用文本层确定性快捷路径，专测 OCR 兜底逻辑。"""
    monkeypatch.setattr(docx_formula_ocr, "_text_layer_formula_latex", lambda entry: None)


_FORMULA = "E = mc^2 ± 2 / x_i = y_1 ± 3"
_LATEX = r"E = mc^{2} \pm 2 / x_i = y_1 \pm 3"


class _StubRecognizer:
    def __init__(self, latex: str, available: bool = True) -> None:
        self.latex = latex
        self.available = available
        self.calls = 0

    def recognize(self, text: str = "", image: bytes | None = None) -> str:
        self.calls += 1
        assert image
        return self.latex


def _formula_pdf(path: Path, formula: str) -> Path:
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 100), "Introduction paragraph in English.", fontsize=11)
    page.insert_text((72, 140), formula, fontsize=12)
    document.save(str(path))
    document.close()
    return path


def _docx_with_paragraph(path: Path, text: str) -> Path:
    document = Document()
    document.add_paragraph("Introduction paragraph in English.")
    document.add_paragraph(text)
    document.save(str(path))
    return path


def test_ocr_pass_replaces_matching_paragraph_with_omml(tmp_path, monkeypatch):
    _force_ocr(monkeypatch)
    pdf = _formula_pdf(tmp_path / "formula.pdf", _FORMULA)
    target = _docx_with_paragraph(tmp_path / "formula.docx", _FORMULA)
    recognizer = _StubRecognizer(_LATEX)

    changed = restore_formulas_ocr(target, pdf, recognizer=recognizer)

    assert changed == 1
    assert recognizer.calls == 1
    with zipfile.ZipFile(target) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert "<m:oMath" in xml
    assert "Introduction paragraph" in xml


def test_ocr_pass_rejects_low_coverage_result(tmp_path, monkeypatch):
    _force_ocr(monkeypatch)
    pdf = _formula_pdf(tmp_path / "formula.pdf", _FORMULA)
    target = _docx_with_paragraph(tmp_path / "formula.docx", _FORMULA)
    recognizer = _StubRecognizer(r"x + y = z")

    changed = restore_formulas_ocr(target, pdf, recognizer=recognizer)

    assert changed == 0
    with zipfile.ZipFile(target) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert "<m:oMath" not in xml


def test_ocr_pass_skips_when_recognizer_unavailable(tmp_path):
    pdf = _formula_pdf(tmp_path / "formula.pdf", _FORMULA)
    target = _docx_with_paragraph(tmp_path / "formula.docx", _FORMULA)
    recognizer = _StubRecognizer(_LATEX, available=False)

    assert restore_formulas_ocr(target, pdf, recognizer=recognizer) == 0
    assert recognizer.calls == 0


def test_ocr_pass_extracts_formula_from_merged_paragraph(tmp_path, monkeypatch):
    """被并成长段的公式按去空白文本定位，只替换公式片段，正文保留。"""
    _force_ocr(monkeypatch)
    pdf = _formula_pdf(tmp_path / "formula.pdf", _FORMULA)
    target = _docx_with_paragraph(tmp_path / "formula.docx", f"Prefix text {_FORMULA} suffix text")
    recognizer = _StubRecognizer(_LATEX)

    assert restore_formulas_ocr(target, pdf, recognizer=recognizer) == 1
    assert recognizer.calls == 1
    document = Document(str(target))
    assert document.paragraphs[1].text == "Prefix text  suffix text"


def test_normalize_leftarrow_to_minus_when_source_has_minus():
    assert _normalize_recognized_latex(r"\leftarrow g h", "−gh") == "- g h"
    assert _normalize_recognized_latex(r"g \leftarrow h", "g ← h") == r"g \leftarrow h"
    assert _normalize_recognized_latex("g h", "−gh") == "g h"


def test_ocr_validation_requires_known_commands_and_coverage():
    assert _ocr_latex_acceptable(r"\frac{1}{2} g h^{2}", "12gh2")
    assert _ocr_latex_acceptable(r"\begin{array}{cc} a & b \\ c & d \end{array} x_{i}", "abcdxi")
    assert not _ocr_latex_acceptable(r"\foo{ g h^{2} }", "12gh2")
    assert not _ocr_latex_acceptable("x + y = z", "12gh2")
    assert not _ocr_latex_acceptable(r"\sp{r}\sb{i,j}", "rij")


def test_ocr_validation_rejects_runaway_repetition():
    latex = r"g h^{2} " + r"\cdot " * 40

    assert not _ocr_latex_acceptable(latex, "2gh2")


def test_ocr_pass_rejects_unrenderable_commands(tmp_path, monkeypatch):
    _force_ocr(monkeypatch)
    pdf = _formula_pdf(tmp_path / "formula.pdf", _FORMULA)
    target = _docx_with_paragraph(tmp_path / "formula.docx", _FORMULA)
    recognizer = _StubRecognizer(r"\foo{ E = mc^{2} \pm 2 / x_i = y_1 \pm 3 }")

    assert restore_formulas_ocr(target, pdf, recognizer=recognizer) == 0
    with zipfile.ZipFile(target) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert "<m:oMath" not in xml


def test_ocr_pass_replaces_inline_formula_inside_prose_paragraph(tmp_path, monkeypatch):
    """正文+公式并成一段时，只把公式片段变成行内 OMML，正文保持普通文本。"""
    _force_ocr(monkeypatch)
    pdf = _formula_pdf(tmp_path / "formula.pdf", _FORMULA)
    target = _docx_with_paragraph(
        tmp_path / "inline.docx", f"Here we show {_FORMULA} in prose text."
    )
    recognizer = _StubRecognizer(_LATEX)

    changed = restore_formulas_ocr(target, pdf, recognizer=recognizer)

    assert changed == 1
    assert recognizer.calls == 1
    document = Document(str(target))
    assert document.paragraphs[1].text == "Here we show  in prose text."
    with zipfile.ZipFile(target) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert "<m:oMath" in xml
    assert "Here we show" in xml and "in prose text." in xml


def test_ocr_pass_keeps_inline_prose_when_ocr_rejected(tmp_path, monkeypatch):
    _force_ocr(monkeypatch)
    pdf = _formula_pdf(tmp_path / "formula.pdf", _FORMULA)
    inline = f"Here we show {_FORMULA} in prose text."
    target = _docx_with_paragraph(tmp_path / "inline.docx", inline)
    recognizer = _StubRecognizer(r"x + y = z")

    changed = restore_formulas_ocr(target, pdf, recognizer=recognizer)

    assert changed == 0
    document = Document(str(target))
    assert document.paragraphs[1].text == inline
    with zipfile.ZipFile(target) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert "<m:oMath" not in xml


def test_ocr_pass_prefers_text_layer_without_calling_model(tmp_path):
    pdf = _formula_pdf(tmp_path / "formula.pdf", _FORMULA)
    target = _docx_with_paragraph(tmp_path / "formula.docx", _FORMULA)

    class _NeverCalled:
        available = True
        calls = 0

        def recognize(self, text: str = "", image: bytes | None = None) -> str:
            self.calls += 1
            raise AssertionError("文本层完整时不应调用公式模型")

    recognizer = _NeverCalled()
    changed = restore_formulas_ocr(target, pdf, recognizer=recognizer)

    assert changed == 1
    assert recognizer.calls == 0
    with zipfile.ZipFile(target) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert "<m:oMath" in xml


def test_text_layer_formula_requires_exact_signature():
    assert docx_formula_ocr._text_layer_formula_latex(
        {
            "text": "E = mc^2 ± 2",
            "signature": "emc22",
            "compact": "E=mc^2±2",
        }
    )
    assert (
        docx_formula_ocr._text_layer_formula_latex(
            {"text": "E = mc^2 ± 2", "signature": "zzzz", "compact": "E=mc^2±2"}
        )
        is None
    )


def test_ocr_pass_text_only_mode_needs_no_model(tmp_path, monkeypatch):
    from convert_tool.infrastructure.analysis import recognizers

    pdf = _formula_pdf(tmp_path / "formula.pdf", _FORMULA)
    target = _docx_with_paragraph(tmp_path / "formula.docx", _FORMULA)
    monkeypatch.setattr(
        recognizers,
        "InProcessPix2TexRecognizer",
        lambda: (_ for _ in ()).throw(AssertionError("不允许加载公式模型")),
    )

    changed = restore_formulas_ocr(target, pdf, allow_model=False)

    assert changed == 1
    with zipfile.ZipFile(target) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert "<m:oMath" in xml


def test_pix2tex_decode_cap_bounds_runaway_output():
    from convert_tool.infrastructure.analysis.pix2tex_engine import decode_cap

    assert decode_cap("") == 512
    assert decode_cap("γk = |tk −tk−1|") == 54
    assert decode_cap("a" * 100) == 512
