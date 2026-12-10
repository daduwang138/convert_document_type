"""OCR 精度门禁：真实样本逐字比对，退化即失败。

真值来自人工逐字转录，含个人信息，存放在 `tests/测试文件/ground_truth.json`
（该目录已 gitignore）。真值或样本缺失时按约定 skip，而不是伪造通过。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))

TRUTH_FILE = ROOT / "tests" / "测试文件" / "ground_truth.json"


def _tool():
    from tools import eval_ocr_precision

    return eval_ocr_precision


def test_real_samples_meet_ocr_precision_gate():
    """手写件 / 红章件 / 证件件 的字符级错误率必须低于真值文件设定的上限。"""
    if not TRUTH_FILE.is_file():
        import pytest

        pytest.skip("未找到真实样本真值文件（tests/测试文件/ground_truth.json）")
    tool = _tool()
    truth = tool.load_truth()
    if not truth:
        import pytest

        pytest.skip("真值文件为空")

    payload = tool.run()
    assert payload["status"] != "skipped", payload.get("reason")

    failures = {
        name: row for name, row in payload["results"].items() if row.get("status") == "fail"
    }
    assert not failures, f"OCR 精度退化: {failures}"

    # 每个样本都应真正跑到（缺样本会被标 missing_sample，不算通过）
    for name, row in payload["results"].items():
        assert row.get("status") == "ok", f"{name} 未通过: {row}"
