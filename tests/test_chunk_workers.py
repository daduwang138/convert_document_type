"""分块并发的默认值：按 CPU / 内存推导，并允许环境变量覆盖。

这些断言锁住三件事：
* 环境变量 `CONVERT_CHUNK_WORKERS` / `CONVERT_CHUNK_PAGES` 优先生效（运维调优入口）；
* 没设环境变量时并发数有上限（实测 6 之后不再提速），且小内存机器会被下调；
* 非法取值不抛异常，退回默认。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def test_worker_env_override_wins(monkeypatch):
    from convert_tool.infrastructure.converters.docx_chunks import default_chunk_workers

    monkeypatch.setenv("CONVERT_CHUNK_WORKERS", "2")
    assert default_chunk_workers() == 2
    monkeypatch.setenv("CONVERT_CHUNK_WORKERS", "9")
    assert default_chunk_workers() == 9, "显式覆盖不受内置上限约束"


def test_worker_invalid_env_falls_back(monkeypatch):
    from convert_tool.infrastructure.converters.docx_chunks import default_chunk_workers

    monkeypatch.setenv("CONVERT_CHUNK_WORKERS", "abc")
    assert 1 <= default_chunk_workers() <= 6


def test_worker_default_capped_and_at_least_two(monkeypatch):
    from convert_tool.infrastructure.converters import docx_chunks

    monkeypatch.delenv("CONVERT_CHUNK_WORKERS", raising=False)
    monkeypatch.setattr(docx_chunks.os, "cpu_count", lambda: 64)
    monkeypatch.setattr(docx_chunks, "total_memory_gb", lambda: 32.0)
    monkeypatch.setattr(docx_chunks, "available_memory_gb", lambda: 32.0)
    assert docx_chunks.default_chunk_workers() == docx_chunks._MAX_WORKERS

    monkeypatch.setattr(docx_chunks.os, "cpu_count", lambda: 2)
    assert docx_chunks.default_chunk_workers() == 2


def test_worker_default_limited_by_memory(monkeypatch):
    """2 GB 机器最多 1 个分块进程（每个约 0.85 GB，按 40% 内存预算）。"""
    from convert_tool.infrastructure.converters import docx_chunks

    monkeypatch.delenv("CONVERT_CHUNK_WORKERS", raising=False)
    monkeypatch.setattr(docx_chunks.os, "cpu_count", lambda: 16)
    monkeypatch.setattr(docx_chunks, "total_memory_gb", lambda: 2.0)
    assert docx_chunks.default_chunk_workers() == 1


def test_worker_limited_by_current_available_memory(monkeypatch):
    """总内存足够但其他程序占用较多时，按当前可用内存降并发。"""
    from convert_tool.infrastructure.converters import docx_chunks

    monkeypatch.delenv("CONVERT_CHUNK_WORKERS", raising=False)
    monkeypatch.setattr(docx_chunks.os, "cpu_count", lambda: 16)
    monkeypatch.setattr(docx_chunks, "total_memory_gb", lambda: 32.0)
    monkeypatch.setattr(docx_chunks, "available_memory_gb", lambda: 4.2)

    # 预留 1 GB 给分块阶段主进程/系统后，剩余约 3.2 GB，可容纳 3 个 0.85 GB worker。
    assert docx_chunks.default_chunk_workers() == 3

    monkeypatch.setattr(docx_chunks, "available_memory_gb", lambda: 2.9)
    assert docx_chunks.default_chunk_workers() == 2


def test_available_memory_never_exceeds_total(monkeypatch):
    from convert_tool.infrastructure.converters import docx_chunks

    monkeypatch.delenv("CONVERT_CHUNK_WORKERS", raising=False)
    monkeypatch.setattr(docx_chunks.os, "cpu_count", lambda: 16)
    monkeypatch.setattr(docx_chunks, "total_memory_gb", lambda: 2.0)
    monkeypatch.setattr(docx_chunks, "available_memory_gb", lambda: 32.0)

    # 探测异常或容器口径给出超过总量的值时，按总量预留，仍至少保留 1 个 worker。
    assert docx_chunks.default_chunk_workers() == 1


def test_chunk_pages_override(monkeypatch):
    from convert_tool.infrastructure.converters.docx_chunks import chunk_pages

    monkeypatch.setenv("CONVERT_CHUNK_PAGES", "5")
    assert chunk_pages(10) == 5
    monkeypatch.setenv("CONVERT_CHUNK_PAGES", "0")
    assert chunk_pages(10) == 1, "0 会被夹到 1 页一块"
    monkeypatch.setenv("CONVERT_CHUNK_PAGES", "x")
    assert chunk_pages(10) == 10
    monkeypatch.delenv("CONVERT_CHUNK_PAGES")
    assert chunk_pages(10) == 10


def test_total_memory_probe_returns_positive_or_none():
    from convert_tool.infrastructure.converters.docx_chunks import total_memory_gb

    memory = total_memory_gb()
    assert memory is None or memory > 0.5
