"""PDF→DOCX 执行计划的决策矩阵：纯函数、可枚举、无 IO。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from convert_tool.infrastructure.converters.fidelity.decision import (
    DEFAULT_THRESHOLDS,
    DocxFacts,
    DocxThresholds,
    Route,
    decide,
)
from convert_tool.infrastructure.converters.fidelity.ir import DocumentIR, PageIR, PageKind


def _page(kind: PageKind = PageKind.BODY, image_count: int = 0) -> PageIR:
    return PageIR(
        index=0,
        width=595.0,
        height=842.0,
        kind=kind,
        form_score=0.0,
        line_count=40,
        rule_count=0,
        image_count=image_count,
        table_area_ratio=0.0,
        column_count=1,
        reasons=(),
    )


def _ir(pages: tuple[PageIR, ...]) -> DocumentIR:
    return DocumentIR(source=SimpleNamespace(), pages=pages)  # type: ignore[arg-type]


def _facts(**overrides) -> DocxFacts:
    base = {"source_pages": 10, "file_size_mb": 1.0}
    base.update(overrides)
    return DocxFacts(**base)  # type: ignore[arg-type]


def test_scanned_wins_over_everything():
    plan = decide(_facts(scanned=True, fixed_requested=True), _ir((_page(PageKind.FORM),)))
    assert plan.route is Route.SCANNED


def test_explicit_fixed_wins_over_engine_heuristics():
    plan = decide(_facts(fixed_requested=True), _ir((_page(PageKind.FORM),)))
    assert plan.route is Route.FIXED


def test_all_form_pages_choose_coordinate_with_pdf2docx_fallback():
    plan = decide(_facts(), _ir((_page(PageKind.FORM), _page(PageKind.FORM))))
    assert plan.route is Route.COORDINATE
    assert plan.fallback is Route.PDF2DOCX


def test_plain_body_document_uses_pdf2docx():
    assert decide(_facts(), _ir((_page(),))).route is Route.PDF2DOCX


def test_missing_ir_falls_back_to_pdf2docx():
    assert decide(_facts()).route is Route.PDF2DOCX


@pytest.mark.parametrize(
    ("pages", "size_mb", "expected"),
    [
        (DEFAULT_THRESHOLDS.dense_figure_min_pages, 21.0, Route.FIXED_GUARD),
        (DEFAULT_THRESHOLDS.dense_figure_min_pages - 1, 21.0, Route.PDF2DOCX),
        (DEFAULT_THRESHOLDS.dense_figure_min_pages, 19.0, Route.PDF2DOCX),
    ],
)
def test_dense_figure_thresholds(pages, size_mb, expected):
    ir = _ir(tuple(_page(image_count=1) for _ in range(12)))
    assert decide(_facts(source_pages=pages, file_size_mb=size_mb), ir).route is expected


def test_dense_figure_requires_enough_image_pages():
    sparse = _ir(tuple(_page(image_count=0) for _ in range(12)))
    assert decide(_facts(source_pages=54, file_size_mb=21.0), sparse).route is Route.PDF2DOCX


def test_extreme_long_threshold():
    limit = DEFAULT_THRESHOLDS.extreme_long_pages
    assert decide(_facts(source_pages=limit)).route is Route.FIXED_GUARD
    assert decide(_facts(source_pages=limit - 1)).route is Route.PDF2DOCX


def test_explicit_flow_disables_conservative_fixed_routes():
    facts = _facts(source_pages=911, file_size_mb=50.0, auto_mode=False)
    assert decide(facts).route is Route.PDF2DOCX


def test_single_page_multicolumn_uses_fixed_layout_even_in_flow():
    facts = _facts(source_pages=1, dense_single_page=True, multi_column=True, auto_mode=False)
    assert decide(facts).route is Route.FIXED_LAYOUT


def test_single_page_needs_both_density_and_columns():
    assert (
        decide(_facts(source_pages=1, dense_single_page=True, multi_column=False)).route
        is Route.PDF2DOCX
    )
    assert (
        decide(_facts(source_pages=2, dense_single_page=True, multi_column=True)).route
        is Route.PDF2DOCX
    )


def test_thresholds_are_overridable():
    relaxed = DocxThresholds(extreme_long_pages=5)
    assert decide(_facts(source_pages=5), thresholds=relaxed).route is Route.FIXED_GUARD
    assert decide(_facts(source_pages=5)).route is Route.PDF2DOCX
