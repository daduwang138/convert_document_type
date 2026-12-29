from __future__ import annotations

import json

from tests.conftest import ROOT
from tools import build_benchmark_dashboard as dashboard
from tools.build_benchmark_dashboard import (
    build_markdown,
    main,
    record_history,
    snapshot_from_baselines,
)


def test_dashboard_matches_baselines() -> None:
    current = (ROOT / "docs" / "BENCHMARK.md").read_text(encoding="utf-8").replace("\r\n", "\n")
    assert current == build_markdown()


def test_dashboard_headline_metrics() -> None:
    markdown = build_markdown()
    assert "| 行位置分 | 0.9800 |" in markdown
    assert "| 严格对齐率 | 0.9794 |" in markdown
    assert "| 行位置分 | 0.9806 |" in markdown
    assert "| 严格对齐率 | 0.9813 |" in markdown
    assert "88.12%" in markdown
    assert "96.87%" in markdown
    assert "90.57%" in markdown
    assert "98.58%" in markdown
    assert "85.41%" in markdown
    assert "| clean-200 | 0.49% | 0.9667 | 88.89%（8/9）" in markdown
    assert "911 页固定版式" in markdown
    assert "| 911 页整份（页数守护保守档） | **403.21 s** / 约 2927 MB / 156.9 MB |" in markdown
    assert "| 100 页文本层基准（6 并发） | **25.32 s** |" in markdown
    assert "## 公开语料扩展基准（111 份，2026-12-20）" in markdown
    assert "| 可编辑流式 flow | 105/111 | 0.9752 | 0.9685 | 0.9858 | 1.0000 | 0.8648 |" in markdown
    assert (
        "| 定位式固定版式 fixed | 106/111 | 0.9756 | 0.9712 | 0.9875 | 1.0000 | 0.9256 |"
        in markdown
    )


def test_dashboard_structure_section_always_explains_editability() -> None:
    """看板用产物结构说明可编辑性，并注明行位置分不能说明可编辑性。"""
    markdown = build_markdown()
    assert "## Word 产物结构（PDF→Word）" in markdown
    assert "文本框按原坐标摆放时接近满分，不能说明可编辑性" in markdown


def test_dashboard_structure_section_reports_metrics(tmp_path, monkeypatch) -> None:
    baseline = tmp_path / "docx_structure.json"
    baseline.write_text(
        json.dumps(
            {
                "layout": "auto",
                "max_pages": 20,
                "summary": {
                    "documents": 6,
                    "ok": 6,
                    "editable_document_rate": 0.25,
                    "mean_editable_ratio": 0.5,
                    "kinds": {"reflow": 1, "mixed": 2, "fixed": 3, "raster": 0, "empty": 0},
                    "tables": 7,
                    "textboxes": 90,
                    "heading_paragraphs": 4,
                    "list_items": 5,
                },
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(dashboard, "BASELINES", tmp_path)

    text = "\n".join(dashboard._structure_rows())

    assert "公开语料 6 份，每份取前 20 页，自动模式，成功 6 份" in text
    assert "| 整份可重排的文档占比 | 0.2500 |" in text
    assert "| 平均可编辑块占比 | 0.5000 |" in text
    assert (
        "| 产物形态（可重排 / 部分定位 / 保留原版式 / 整页图片 / 无文字） | 1 / 2 / 3 / 0 / 0 |"
        in text
    )
    assert "| Word 表格总数 | 7 |" in text
    assert "数据源：`docs/baselines/docx_structure.json`" in text


def test_dashboard_structure_section_without_baseline_tells_how_to_generate(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.setattr(dashboard, "BASELINES", tmp_path)

    text = "\n".join(dashboard._structure_rows())

    assert "结构基线尚未生成" in text
    assert "tools.eval_docx_structure --write" in text


def test_dashboard_check_reports_stale(tmp_path) -> None:
    stale = tmp_path / "BENCHMARK.md"
    stale.write_text("stale\n", encoding="utf-8")
    assert main(["--check", "--output", str(stale)]) == 1
    assert main(["--output", str(stale)]) == 0
    assert main(["--check", "--output", str(stale)]) == 0


def test_history_curve_is_rendered() -> None:
    markdown = build_markdown()
    assert "## 版本曲线" in markdown
    assert "`24321e0`" in markdown
    assert (
        "| 2026-12-18 | `24321e0` | 0.9551 / 0.9290 | 0.9526 / 0.9169 | 72.47% | 73.56% | 0.9607 | 77.78% |"
        in markdown
    )
    # 历史快照保留旧口径值，当前表格基线从最新 table_cer 读取
    assert "| clean-200 | 0.49% | 0.9667 | 88.89%（8/9）" in markdown


def test_record_history_deduplicates_same_commit_and_metrics(tmp_path) -> None:
    history = tmp_path / "history.json"
    first = record_history(history, recorded_at="2026-12-18", commit="abc123")
    assert first["formula_editable_rate"] == 0.8812
    assert first["table_structure_rate"] == 0.8889
    snapshot_from_baselines()

    again = record_history(history, recorded_at="2026-12-18", commit="abc123")
    assert again == first
    lines = __import__("json").loads(history.read_text(encoding="utf-8"))
    assert len(lines) == 1

    record_history(history, recorded_at="2026-12-19", commit="def456")
    lines = __import__("json").loads(history.read_text(encoding="utf-8"))
    assert [item["commit"] for item in lines] == ["abc123", "def456"]
    markdown = build_markdown(history)
    assert "`abc123`" in markdown and "`def456`" in markdown
