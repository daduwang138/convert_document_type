"""转换质量评分：页面完整性、文本召回率、逐页渲染相似度。"""

from __future__ import annotations

import shutil

import pytest

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.operations.compare import compare_pdf, compare_quality
from convert_tool.infrastructure.operations.params import CompareParams
from convert_tool.infrastructure.operations.source_names import bind_source_names


def _pdf(path, pages: list[str]) -> None:
    import pymupdf

    document = pymupdf.open()
    for text in pages:
        document.new_page().insert_text((72, 72), text)
    document.save(path)
    document.close()


def _report(path) -> str:
    return path.read_text(encoding="utf-8")


def test_identical_files_score_full_marks(tmp_path):
    pdf = tmp_path / "a.pdf"
    _pdf(pdf, ["Alpha content one", "Beta content two"])
    copy = tmp_path / "b.pdf"
    shutil.copy(pdf, copy)
    out = tmp_path / "report.md"

    compare_quality([pdf, copy], out, CompareParams.from_mapping({}))

    report = _report(out)
    assert "100.0%" in report
    assert "优秀" in report
    assert "| 2 / 2 |" in report  # 页面完整性
    assert "| 1 | 100.0% | 100.0% |" in report


def test_missing_text_lowers_recall(tmp_path):
    original = tmp_path / "orig.pdf"
    _pdf(original, ["Alpha content one", "Beta content two"])
    degraded = tmp_path / "degraded.pdf"
    # 第一页大量丢字（只剩 Alpha），验证召回率能反映内容丢失。
    _pdf(degraded, ["Alpha", "Beta content two"])
    out = tmp_path / "report.md"

    compare_quality([original, degraded], out, CompareParams.from_mapping({}))

    report = _report(out)
    recall_line = next(line for line in report.splitlines() if "文本召回率" in line)
    value = float(recall_line.split("|")[2].strip().rstrip("%"))
    assert 0 < value < 100  # 部分丢失，但不是零


def test_missing_pages_are_flagged(tmp_path):
    original = tmp_path / "orig.pdf"
    _pdf(original, ["one", "two", "three"])
    truncated = tmp_path / "truncated.pdf"
    _pdf(truncated, ["one"])
    out = tmp_path / "report.md"

    compare_quality([original, truncated], out, CompareParams.from_mapping({}))

    report = _report(out)
    assert "| 1 / 3 |" in report
    assert "缺页" in report


def test_empty_result_page_is_flagged(tmp_path):
    original = tmp_path / "orig.pdf"
    _pdf(original, ["content here", "more content"])
    blank = tmp_path / "blank.pdf"
    import pymupdf

    document = pymupdf.open()
    document.new_page().insert_text((72, 72), "content here")
    document.new_page()  # 第二页空白
    document.save(blank)
    document.close()
    out = tmp_path / "report.md"

    compare_quality([original, blank], out, CompareParams.from_mapping({}))

    assert "内容丢失页" in _report(out)


def test_requires_exactly_two_files(tmp_path):
    pdf = tmp_path / "a.pdf"
    _pdf(pdf, ["x"])
    with pytest.raises(InvalidOperationInputError, match="恰好 2 个文件"):
        compare_quality([pdf], tmp_path / "out.md", CompareParams.from_mapping({}))


def test_rejects_bad_dpi(tmp_path):
    pdf = tmp_path / "a.pdf"
    _pdf(pdf, ["x"])
    with pytest.raises(InvalidOperationInputError, match="dpi"):
        compare_quality([pdf, pdf], tmp_path / "out.md", CompareParams.from_mapping({"dpi": "9"}))


def test_report_contains_required_sections(tmp_path):
    pdf = tmp_path / "a.pdf"
    _pdf(pdf, ["x"])
    out = tmp_path / "report.md"

    compare_quality([pdf, pdf], out, CompareParams.from_mapping({}))

    report = _report(out)
    for section in ("# 转换质量报告", "## 总览", "## 逐页指标", "页面完整性", "疑似丢字"):
        assert section in report


def test_quality_report_is_registered():
    from convert_tool.domain.value_objects import OperationType
    from convert_tool.infrastructure.operations.factory import build_operation_registry

    items = {item.operation: item for item in build_operation_registry().capabilities()}
    assert items[OperationType.PDF_COMPARE].category == "比较与分析"
    assert items[OperationType.PDF_COMPARE].min_files == 2


def test_compare_reports_use_original_source_names(tmp_path):
    first = tmp_path / "4f2a9c.pdf"
    second = tmp_path / "9b8e1d.pdf"
    _pdf(first, ["same"])
    _pdf(second, ["changed"])
    quality_out = tmp_path / "quality.md"
    diff_out = tmp_path / "diff.md"

    with bind_source_names([(first, "原始稿.pdf"), (second, "转换结果.pdf")]):
        compare_quality([first, second], quality_out, CompareParams.from_mapping({}))
        compare_pdf([first, second], diff_out, CompareParams.from_mapping({}))

    quality = _report(quality_out)
    assert "原始稿.pdf" in quality and "转换结果.pdf" in quality
    assert "4f2a9c.pdf" not in quality and "9b8e1d.pdf" not in quality
    diff = _report(diff_out)
    assert "原始稿.pdf" in diff and "转换结果.pdf" in diff
    assert "4f2a9c.pdf" not in diff and "9b8e1d.pdf" not in diff
