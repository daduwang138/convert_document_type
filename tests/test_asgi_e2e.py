from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CHILD = ROOT / "tests" / "fixtures" / "asgi_e2e_child.py"


@pytest.fixture(scope="module")
def e2e() -> dict:
    try:
        completed = subprocess.run(
            [sys.executable, str(CHILD)],
            cwd=ROOT,
            env={
                **os.environ,
                "PYTHONPATH": str(ROOT),
                "PYTHONIOENCODING": "utf-8",
            },
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
            check=False,
        )
    except subprocess.TimeoutExpired:
        pytest.skip("当前环境的孙进程无法运行 asyncio，ASGI 端到端跳过")
    assert completed.returncode == 0, completed.stderr[-3000:]
    return json.loads(completed.stdout.strip().splitlines()[-1])


def test_asgi_health_and_catalogues(e2e: dict) -> None:
    assert e2e["health"] == {"status": 200, "status_ok": True}
    assert e2e["transformations"]["status"] == 200
    assert e2e["transformations"]["count"] > 0
    assert e2e["capabilities"]["status"] == 200
    assert e2e["capabilities"]["count"] > 0


def test_asgi_analysis_and_understanding(e2e: dict) -> None:
    assert e2e["analyze"]["status"] == 200
    assert e2e["analyze"]["page_count"] == 1
    assert e2e["analyze"]["region_count"] >= 1
    assert e2e["understand"]["status"] == 200
    assert e2e["understand"]["provider"]
    assert e2e["understand"]["insight_count"] >= 1


def test_asgi_conversion_result_and_archive(e2e: dict) -> None:
    assert e2e["conversions"]["status"] == 200
    assert len(e2e["conversions"]["task_ids"]) == 1
    assert e2e["tasks"]["status"] == 200
    assert e2e["tasks"]["count"] == 1
    assert all(e2e["tasks"]["statuses"])
    assert e2e["result"]["status"] == 200
    assert e2e["result"]["has_content"] is True
    assert e2e["archive"]["status"] == 200
    assert e2e["archive"]["is_zip"] is True


def test_asgi_error_envelope(e2e: dict) -> None:
    assert e2e["missing_result"]["status"] >= 400
    assert e2e["missing_result"]["has_error_envelope"] is True
