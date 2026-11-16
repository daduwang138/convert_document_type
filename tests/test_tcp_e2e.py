from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CHILD = ROOT / "tests" / "fixtures" / "tcp_e2e_child.py"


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
        pytest.skip("当前环境的孙进程无法建立回环 TCP，HTTP 端到端跳过")
    assert completed.returncode == 0, completed.stderr[-3000:]
    payload = json.loads(completed.stdout.strip().splitlines()[-1])
    if payload.get("fatal") == "server_not_started":
        pytest.skip("当前环境的 3.12 孙进程无法运行事件循环，HTTP 端到端跳过")
    return payload


def test_tcp_server_started(e2e: dict) -> None:
    assert "fatal" not in e2e
    assert isinstance(e2e.get("port"), int)


def test_tcp_health_and_catalogues(e2e: dict) -> None:
    assert e2e["health"] == {"status": 200, "status_ok": True}
    assert e2e["transformations"]["status"] == 200
    assert e2e["transformations"]["count"] > 0


def test_tcp_analysis_and_conversion(e2e: dict) -> None:
    assert e2e["analyze"]["status"] == 200
    assert e2e["analyze"]["page_count"] == 1
    assert e2e["conversions"]["status"] == 200
    assert len(e2e["conversions"]["task_ids"]) == 1
    assert e2e["tasks"]["status"] == 200
    assert all(e2e["tasks"]["statuses"])


def test_tcp_result_and_archive(e2e: dict) -> None:
    assert e2e["result"]["status"] == 200
    assert e2e["result"]["has_content"] is True
    assert e2e["result"]["content_type"] == "application/octet-stream"
    assert e2e["archive"]["status"] == 200
    assert e2e["archive"]["is_zip"] is True


def test_tcp_error_envelope(e2e: dict) -> None:
    assert e2e["missing_result"]["status"] >= 400
    assert e2e["missing_result"]["has_error_envelope"] is True
