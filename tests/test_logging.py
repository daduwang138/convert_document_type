"""日志模块：每次启动一个新文件、级别开关、旧文件清理。"""

from __future__ import annotations

import json
import logging
import os
import re
import time

import pytest

from convert_tool.infrastructure.observability import (
    configure_logging,
    current_log_file,
    log_directory,
    reset_logging,
    resolve_level,
)

ENV_KEYS = (
    "CONVERT_LOG_LEVEL",
    "CONVERT_LOG_DIR",
    "CONVERT_LOG_FILE",
    "CONVERT_LOG_KEEP",
    "CONVERT_STORAGE_DIR",
)


@pytest.fixture(autouse=True)
def clean_logging(monkeypatch):
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    reset_logging()
    yield
    reset_logging()


def _flush() -> None:
    for handler in logging.getLogger("convert_tool").handlers:
        handler.flush()


def test_each_start_creates_timestamped_file(tmp_path):
    path = configure_logging(log_dir=tmp_path, enable_file=True)

    assert path is not None and path.exists()
    assert re.fullmatch(r"app-\d{8}-\d{6}-\d+(-\d+)?\.log", path.name)
    assert current_log_file() == path
    _flush()
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert any(item["message"].startswith("logging_ready") for item in records)


def test_restart_creates_a_new_file(tmp_path):
    first = configure_logging(log_dir=tmp_path, enable_file=True)
    reset_logging()
    second = configure_logging(log_dir=tmp_path, enable_file=True)

    assert first is not None and second is not None
    assert first != second
    assert first.exists() and second.exists()


def test_repeated_call_in_one_process_reuses_file(tmp_path):
    first = configure_logging(log_dir=tmp_path, enable_file=True)
    second = configure_logging(log_dir=tmp_path, enable_file=True)

    assert first == second
    assert len(list(tmp_path.glob("app-*.log"))) == 1


def test_old_logs_are_pruned(tmp_path):
    now = time.time()
    for index, name in enumerate(("app-old-1.log", "app-old-2.log", "app-old-3.log")):
        path = tmp_path / name
        path.write_text("{}", encoding="utf-8")
        stamp = now - (3 - index) * 60
        os.utime(path, (stamp, stamp))

    configure_logging(log_dir=tmp_path, enable_file=True, keep=2)

    remaining = sorted(item.name for item in tmp_path.glob("app-*.log"))
    assert len(remaining) == 2
    assert "app-old-3.log" in remaining


def test_file_logging_can_be_disabled(monkeypatch, tmp_path):
    monkeypatch.setenv("CONVERT_LOG_FILE", "0")

    assert configure_logging(log_dir=tmp_path) is None
    assert current_log_file() is None
    assert not list(tmp_path.glob("app-*.log"))


def test_level_switch_and_invalid_fallback(monkeypatch, tmp_path):
    monkeypatch.setenv("CONVERT_LOG_LEVEL", "DEBUG")
    assert resolve_level() == logging.DEBUG
    configure_logging(log_dir=tmp_path)
    assert logging.getLogger("convert_tool").level == logging.DEBUG

    reset_logging()
    monkeypatch.setenv("CONVERT_LOG_LEVEL", "LOUD")
    assert resolve_level() == logging.INFO


def test_records_are_json_lines(tmp_path):
    path = configure_logging(log_dir=tmp_path, enable_file=True)
    assert path is not None

    logging.getLogger("convert_tool.test").info("hello log")
    _flush()
    lines = path.read_text(encoding="utf-8").splitlines()
    payload = json.loads(lines[-1])
    assert payload["message"] == "hello log"
    assert payload["level"] == "INFO"
    assert "request_id" in payload


def test_log_directory_follows_storage_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("CONVERT_STORAGE_DIR", str(tmp_path))
    assert log_directory() == tmp_path / "logs"

    monkeypatch.setenv("CONVERT_LOG_DIR", str(tmp_path / "custom"))
    assert log_directory() == tmp_path / "custom"


def test_tests_do_not_write_logs_by_default():
    """pytest 进程内默认不落文件，避免仓库里堆日志。"""
    assert configure_logging() is None
    assert current_log_file() is None
