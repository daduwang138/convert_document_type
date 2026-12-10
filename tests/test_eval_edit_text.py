"""P3 文本替换 100% 评测门禁。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))


def _tools():
    from tools import eval_edit_text

    return eval_edit_text


def test_edit_text_eval_meets_100_percent(tmp_path):
    results = _tools().run(tmp_path)
    assert {row["scenario"] for row in results} == {
        "cn_equal_length",
        "en_equal_length",
        "multi_occurrence",
        "multi_pair",
        "color_inherit",
        "delete_only",
        "not_found_raises",
    }
    failures = [row for row in results if row["status"] != "ok"]
    assert not failures, f"文本替换未达 100%: {failures}"
