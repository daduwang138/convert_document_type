from __future__ import annotations

import os

from convert_tool.config.settings import (
    MAX_CONCURRENT_BATCHES_CAP,
    Settings,
    auto_concurrency,
)


def test_auto_concurrency_bounds():
    assert auto_concurrency() >= 1
    assert auto_concurrency() <= MAX_CONCURRENT_BATCHES_CAP
    assert auto_concurrency(cap=2) == 2


def test_auto_concurrency_scales_with_cpu(monkeypatch):
    monkeypatch.setattr(os, "cpu_count", lambda: 32)
    assert auto_concurrency() == 5
    monkeypatch.setattr(os, "cpu_count", lambda: 8)
    assert auto_concurrency() == 4
    monkeypatch.setattr(os, "cpu_count", lambda: 4)
    assert auto_concurrency() == 2
    monkeypatch.setattr(os, "cpu_count", lambda: 2)
    assert auto_concurrency() == 1
    monkeypatch.setattr(os, "cpu_count", lambda: None)
    assert auto_concurrency() == 1


def test_env_override_is_capped(monkeypatch, tmp_path):
    monkeypatch.setenv("CONVERT_MAX_CONCURRENT_BATCHES", "99")
    settings = Settings.from_env()
    assert settings.max_concurrent_batches == 5

    monkeypatch.setenv("CONVERT_MAX_CONCURRENT_BATCHES", "3")
    assert Settings.from_env().max_concurrent_batches == 3


def test_default_uses_auto(monkeypatch, tmp_path):
    monkeypatch.delenv("CONVERT_MAX_CONCURRENT_BATCHES", raising=False)
    assert Settings.from_env().max_concurrent_batches == auto_concurrency()


def test_batch_task_workers_default_two_and_capped_by_gate(monkeypatch):
    """批内并行度默认 2、可调，但不会超过闸门上限；非法值按最低 1 处理。"""
    monkeypatch.delenv("CONVERT_BATCH_TASK_WORKERS", raising=False)
    monkeypatch.setenv("CONVERT_MAX_CONCURRENT_BATCHES", "1")
    assert Settings.from_env().batch_task_workers == 1

    monkeypatch.setenv("CONVERT_MAX_CONCURRENT_BATCHES", "5")
    assert Settings.from_env().batch_task_workers == 2

    monkeypatch.setenv("CONVERT_BATCH_TASK_WORKERS", "4")
    assert Settings.from_env().batch_task_workers == 4

    monkeypatch.setenv("CONVERT_BATCH_TASK_WORKERS", "0")
    assert Settings.from_env().batch_task_workers == 1
