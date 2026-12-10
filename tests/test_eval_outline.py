"""P5 自动大纲 100% 评测门禁。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))


def _tools():
    from tools import eval_outline

    return eval_outline


def test_outline_eval_meets_100_percent(tmp_path):
    results = _tools().run(tmp_path)
    assert {row["scenario"] for row in results} == {
        "structured_outline",
        "header_not_heading",
        "no_headings_raises",
        "no_text_layer_raises",
    }
    failures = [row for row in results if row["status"] != "ok"]
    assert not failures, f"大纲未达 100%: {failures}"
