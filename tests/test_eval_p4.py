"""P4 优化与安全 100% 评测门禁。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))


def _tools():
    from tools import eval_p4

    return eval_p4


def test_p4_eval_meets_100_percent(tmp_path):
    results = _tools().run(tmp_path)
    assert {row["scenario"] for row in results} == {
        "encrypt_requires_password",
        "encrypt_correct_readable",
        "decrypt_restores",
        "compress_preserves_text",
        "strong_reduces_image",
        "remove_watermark",
        "smart_redact",
        "enhance_keeps_pages",
        "pdfa_dependency_boundary",
    }
    failures = [row for row in results if row["status"] != "ok"]
    assert not failures, f"P4 未达 100%: {failures}"
