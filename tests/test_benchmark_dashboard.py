from __future__ import annotations

from tests.conftest import ROOT
from tools.build_benchmark_dashboard import build_markdown, main


def test_dashboard_matches_baselines() -> None:
    current = (ROOT / "docs" / "BENCHMARK.md").read_text(encoding="utf-8").replace("\r\n", "\n")
    assert current == build_markdown()


def test_dashboard_headline_metrics() -> None:
    markdown = build_markdown()
    assert "| 行位置分 | 0.9551 |" in markdown
    assert "| 严格对齐率 | 0.9290 |" in markdown
    assert "72.47%" in markdown
    assert "73.56%" in markdown
    assert "| clean-200 | 0.49% | 0.9607 | 77.78%（7/9）" in markdown
    assert "911 页固定版式" in markdown


def test_dashboard_check_reports_stale(tmp_path) -> None:
    stale = tmp_path / "BENCHMARK.md"
    stale.write_text("stale\n", encoding="utf-8")
    assert main(["--check", "--output", str(stale)]) == 1
    assert main(["--output", str(stale)]) == 0
    assert main(["--check", "--output", str(stale)]) == 0
