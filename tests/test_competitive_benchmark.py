"""外部对照基准的可复现性守卫：报告里引用的核心结果必须能被测试重跑出来。"""

from __future__ import annotations

import pytest


def test_markdown_benchmark_matches_external_reference_when_installed():
    from tools.competitive_benchmark import benchmark_markdown

    result = benchmark_markdown()
    assert result["ours_score"] == result["total_cases"]
    if result["competitor_score"] is None:
        pytest.skip("未安装 markdown-it-py，跳过外部对照断言")
    # CommonMark/GFM 基础集应与参考实现持平；扩展与安全项不要求对手具备。
    assert result["competitor_score"] >= result["total_cases"] - 4


def test_pdf_text_benchmark_keeps_reading_order_and_lines():
    from tools.competitive_benchmark import benchmark_pdf_text

    result = benchmark_pdf_text()
    cases = result["cases"]
    assert len(cases) == 3
    for case in cases:
        assert case["ours_chars_match"] is True, case["case"]
        assert case["ours_line_fidelity"] is True, case["case"]
    if cases[0]["pdftotext_chars_match"] is not None:
        assert all(case["pdftotext_chars_match"] for case in cases)
