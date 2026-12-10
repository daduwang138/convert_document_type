"""P6 专业格式 100% 评测门禁。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))


def _tools():
    from tools import eval_p6_formats

    return eval_p6_formats


def test_p6_formats_meet_100_percent(tmp_path):
    results = _tools().run(tmp_path)
    assert {row["scenario"] for row in results} == {
        "eml_to_txt",
        "eml_to_md",
        "eml_to_html",
        "eml_html_body",
        "epub_to_txt",
        "epub_to_md",
        "epub_to_html",
        "epub_drm_rejects",
        "cbz_to_pdf",
        "cbz_empty_rejects",
    }
    failures = [row for row in results if row["status"] != "ok"]
    assert not failures, f"P6 未达 100%: {failures}"
