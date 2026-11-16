from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CHILD = ROOT / "tests" / "fixtures" / "portability_child.py"


def _run(cpu: int, storage: Path, host: str = "127.0.0.1") -> dict:
    # 剔除宿主机所有 CONVERT_* 变量，避免隐含配置污染"不同电脑"模拟。
    clean = {k: v for k, v in os.environ.items() if not k.startswith("CONVERT_")}
    completed = subprocess.run(
        [sys.executable, str(CHILD), str(cpu), str(storage), host],
        cwd=ROOT,
        env={**clean, "PYTHONPATH": str(ROOT), "PYTHONIOENCODING": "utf-8"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr[-2000:]
    return json.loads(completed.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize(("cpu", "expected"), [(1, 1), (2, 1), (4, 2), (8, 4), (16, 5), (64, 5)])
def test_concurrency_adapts_to_each_machine(cpu: int, expected: int) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        result = _run(cpu, Path(tmp) / "storage")
    assert result["auto"] == expected
    assert result["effective"] == expected


def test_storage_path_is_independent_of_project_location() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        custom = Path(tmp) / "elsewhere" / "blobs"
        result = _run(4, custom)
    assert result["storage"] == str(custom.resolve())


def test_binding_value_is_preserved_from_environment() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        result = _run(2, Path(tmp) / "s", "192.168.1.50")
    assert result["host"] == "192.168.1.50"


def test_host_concurrency_env_does_not_leak_into_simulation(monkeypatch) -> None:
    monkeypatch.setenv("CONVERT_MAX_CONCURRENT_BATCHES", "5")
    with tempfile.TemporaryDirectory() as tmp:
        result = _run(2, Path(tmp) / "s")
    # 2 核应推导为 1；若宿主 CONVERT_MAX_CONCURRENT_BATCHES 泄漏则会是 5。
    assert result["effective"] == 1
