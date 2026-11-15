from __future__ import annotations

from convert_tool.infrastructure.analysis.formula import to_latex
from convert_tool.infrastructure.analysis.pdf_analysis import PyMuPdfDocumentAnalyzer
from convert_tool.infrastructure.converters.table import (
    _merge_cross_page_tables,
    _normalise,
)
from convert_tool.domain.value_objects import RegionKind
from tests.fixtures.eval_samples import (
    make_borderless_table_pdf,
    make_cross_page_table_pdf,
    make_mixed_layout_pdf,
)


def test_normalise_drops_all_empty_rows():
    rows = _normalise([["a", "b"], [None, ""], ["c", None]])

    assert rows == [["a", "b"], ["c", ""]]


def test_merge_requires_adjacent_pages_and_same_header():
    header = ["Name", "Qty"]
    first = [header, ["A", "1"]]
    second = [header, ["B", "2"]]
    different_header = [["Other", "Qty"], ["C", "3"]]
    different_columns = [["Name", "Qty", "Price"], ["D", "4", "9"]]

    merged = _merge_cross_page_tables(
        [(0, first), (2, second), (3, different_header), (4, different_columns)]
    )

    assert len(merged) == 4
    assert merged[0] == first
    assert merged[1] == second


def test_merge_appends_rows_without_duplicate_header():
    header = ["Name", "Qty"]
    merged = _merge_cross_page_tables(
        [
            (0, [header, ["A", "1"]]),
            (1, [header, ["B", "2"], ["C", "3"]]),
        ]
    )

    assert merged == [
        [["Name", "Qty"], ["A", "1"], ["B", "2"], ["C", "3"]]
    ]


def test_latex_converts_symbols_superscripts_and_subscripts():
    latex = to_latex("E = mc^2 ± 2 / x_i = y_1 ± 3")
    assert r"\pm" in latex
    assert "mc^{2}" in latex
    assert "x_{i}" in latex
    assert "y_{1}" in latex

    unicode_latex = to_latex("∑ α_i x^2 + ∫ x dx ≤ β²")
    assert r"\sum" in unicode_latex
    assert r"\alpha_{i}" in unicode_latex
    assert "x^{2}" in unicode_latex
    assert r"\int" in unicode_latex
    assert r"\leq" in unicode_latex
    assert r"\beta^{2}" in unicode_latex


def test_latex_handles_empty_and_plain_text():
    assert to_latex("") == ""
    assert to_latex("   ") == ""
    assert to_latex("ordinary paragraph") == "ordinary paragraph"


def test_formula_region_carries_latex_candidate(tmp_path):
    source = tmp_path / "mixed.pdf"
    make_mixed_layout_pdf(source)
    analysis = PyMuPdfDocumentAnalyzer().analyze(source)

    formulas = [
        region for region in analysis.regions
        if region.kind is RegionKind.FORMULA
    ]
    assert formulas
    assert all("LaTeX 候选" in (region.note or "") for region in formulas)
    assert any(r"\pm" in (region.note or "") for region in formulas)


def test_advanced_samples_are_reproducible(tmp_path):
    cross = make_cross_page_table_pdf(tmp_path / "cross.pdf")
    borderless = make_borderless_table_pdf(tmp_path / "borderless.pdf")

    assert len(cross) == 5
    assert cross[0] == ["Name", "Qty", "Price"]
    assert len(borderless) == 3
    assert borderless[0] == ["Name", "Qty", "Price"]
