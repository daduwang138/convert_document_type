"""排版保真 100% 门禁：把「排版不跑」从主观标注变成可测指标。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))


def _tools():
    from tools import eval_layout_fidelity

    return eval_layout_fidelity


def test_layout_fidelity_meets_100_percent(tmp_path):
    results = _tools().run(tmp_path)
    assert {row["scenario"] for row in results} == {
        "table_grid_structure",
        "reading_order_two_column",
        "image_relative_position",
        "formula_position",
    }
    failures = [row for row in results if row["status"] != "ok"]
    assert not failures, f"排版保真未达 100%: {failures}"
