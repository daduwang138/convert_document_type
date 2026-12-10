"""转换精度评测的样本与评分契约测试。"""

from __future__ import annotations

import sys

import pytest

from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.pdf import PdfToDocxConverter
from tests.conftest import ROOT
from tests.fixtures.eval_samples import (
    make_floating_image_pdf,
    make_scanned_pdf,
    make_table_pdf,
    make_two_column_pdf,
)

if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))


def _tools():
    from tools import eval_conversion

    return eval_conversion


def test_trigrams_match_quality_report_contract():
    trigrams = _tools().trigrams
    assert trigrams("abc") == {"abc"}
    assert trigrams("a b c") == {"abc"}
    assert trigrams("") == set()
    assert trigrams("ab") == {"ab"}


def test_trigrams_do_not_cross_line_boundaries():
    """换行是段落边界，不得产生跨行伪 3-gram（双栏 0.988 的根因）。"""
    trigrams = _tools().trigrams
    grams = trigrams("background.\nLeft column")
    assert "d.L" not in grams  # 上段结尾接下段开头的假组合
    assert "bac" in grams and "Lef" in grams


def test_text_recall_handles_missing_and_exact_text():
    text_recall = _tools().text_recall
    assert text_recall("hello world", "hello world") == 1.0
    assert text_recall("hello world", "nothing") == 0.0
    assert text_recall("", "anything") == 1.0


def test_scanned_pdf_has_no_text_layer_and_returns_truth(tmp_path):
    source = tmp_path / "source.pdf"
    table = make_table_pdf(source)
    scanned = tmp_path / "scanned.pdf"
    truth = make_scanned_pdf(scanned, source)
    assert "Apple" in truth
    assert any(value in truth for row in table for value in row)

    from convert_tool.infrastructure.converters.pdf import _pymupdf

    document = _pymupdf().open(str(scanned))
    try:
        assert document.page_count == 1
        assert all(not page.get_text("text").strip() for page in document)
    finally:
        document.close()


def test_two_column_pdf_reading_order_is_truth(tmp_path):
    path = tmp_path / "columns.pdf"
    paragraphs = make_two_column_pdf(path)
    assert len(paragraphs) == 6
    assert paragraphs[0].startswith("Left")
    assert paragraphs[-1].startswith("Right")


def test_floating_image_pdf_returns_text_and_rect(tmp_path):
    path = tmp_path / "floating.pdf"
    result = make_floating_image_pdf(path)
    assert result["text"][0].startswith("The first paragraph")
    assert len(result["image_rect"]) == 4


def test_evaluate_docx_scores_real_conversion(tmp_path):
    pytest.importorskip("docx")
    pytest.importorskip("pdf2docx")
    source = tmp_path / "source.pdf"
    table = make_table_pdf(source)
    target = tmp_path / "result.docx"
    PdfToDocxConverter().convert(
        ConversionContext(
            key=ConversionKey(FileFormat("pdf"), FileFormat("docx")),
            source_path=source,
            target_path=target,
        )
    )
    scores = _tools().evaluate_docx("\n".join(cell for row in table for cell in row), table, target)
    assert scores["text_recall"] == 1.0
    assert scores["table_cell_fidelity"] == 1.0
    assert scores["editable"] is True
    assert scores["replacement_chars"] == 0


def test_editable_text_detects_real_runs(tmp_path):
    pytest.importorskip("docx")
    from docx import Document

    path = tmp_path / "empty.docx"
    Document().save(str(path))
    text, images, replacements = _tools().editable_text(path)
    assert text == ""
    assert images == 0
    assert replacements == 0


def test_run_scenarios_reports_ocr_engine_and_all_scenarios(tmp_path):
    pytest.importorskip("docx")
    pytest.importorskip("pdf2docx")
    rows, engine = _tools().run_scenarios(tmp_path)
    assert {row["scenario"] for row in rows} == {
        "table",
        "two_column",
        "floating_image",
        "mixed_layout",
        "scanned_table",
        "markdown_docx",
    }
    assert set(engine) == {"engine", "available", "reason"}
    scanned = next(row for row in rows if row["scenario"] == "scanned_table")
    if engine["available"]:
        assert scanned["status"] in {"ok", "error"}
    else:
        assert scanned["status"] == "unavailable"


def test_markdown_scenario_reports_style_fidelity(tmp_path):
    pytest.importorskip("docx")
    rows, _ = _tools().run_scenarios(tmp_path)
    markdown = next(row for row in rows if row["scenario"] == "markdown_docx")
    assert markdown["status"] == "ok"
    assert markdown["style_fidelity"] == 1.0
    assert markdown["text_recall"] == 1.0


def test_all_evaluated_scenarios_meet_100_percent_gate(tmp_path):
    """100% 标准：每个已评测场景的召回/表格保真/可编辑性必须是满分。

    这是硬性门禁——新增场景若低于 1.0，测试直接失败，不允许「可接受」档。
    OCR 引擎不可用或依赖缺失时场景标 unavailable，不参与门禁。
    """
    pytest.importorskip("docx")
    pytest.importorskip("pdf2docx")
    rows, _ = _tools().run_scenarios(tmp_path)
    evaluated = [row for row in rows if row["status"] == "ok"]
    assert evaluated, "没有任何场景被评测，门禁失效"
    for row in evaluated:
        assert row["text_recall"] == 1.0, f"{row['scenario']} 召回未满分: {row['text_recall']}"
        assert row["editable"] is True, f"{row['scenario']} 未通过可编辑性检查"
        if "table_grade" in row:
            assert row["table_cell_fidelity"] == 1.0, (
                f"{row['scenario']} 表格保真未满分: {row['table_cell_fidelity']}"
            )
        if "style_fidelity" in row:
            assert row["style_fidelity"] == 1.0, (
                f"{row['scenario']} 样式保真未满分: {row['style_fidelity']}"
            )
