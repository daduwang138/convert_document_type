"""架构级保护：线程池余量、后台队列上限、默认任务存储。"""

from __future__ import annotations

import asyncio
import logging

import anyio.to_thread
import pytest
from fastapi import BackgroundTasks, HTTPException

from convert_tool.config.settings import Settings
from convert_tool.domain.exceptions import QueueFullError
from convert_tool.infrastructure.persistence.json_task_repository import JsonFileTaskRepository
from convert_tool.interfaces.http.app import THREAD_POOL_TOKENS, create_app
from convert_tool.interfaces.http.container import Container
from convert_tool.interfaces.http.routers import (
    MAX_ACTIVE_BATCHES,
    resume_task,
    schedule_conversions,
    schedule_ocr_pipeline,
)
from tests.conftest import settings_for


def test_lifespan_raises_thread_pool_ceiling(tmp_path):
    app = create_app(settings_for(tmp_path))

    async def scenario() -> float:
        async with app.router.lifespan_context(app):
            return anyio.to_thread.current_default_thread_limiter().total_tokens

    assert asyncio.run(scenario()) == THREAD_POOL_TOKENS
    # 队列上限必须明显低于线程池容量，给同步端点与轮询留余量。
    assert THREAD_POOL_TOKENS > MAX_ACTIVE_BATCHES


def _full_container(tmp_path) -> Container:
    container = Container(settings_for(tmp_path))
    for _ in range(MAX_ACTIVE_BATCHES):
        container.executor.deferred(lambda: None)
    return container


def test_conversions_rejected_when_queue_full(tmp_path):
    container = _full_container(tmp_path)
    try:
        with pytest.raises(QueueFullError) as raised:
            schedule_conversions(BackgroundTasks(), container, [], "txt")
        assert raised.value.status_code == 429
        assert raised.value.code == "queue_full"
    finally:
        container.close()


def test_ocr_pipeline_rejected_when_queue_full(tmp_path):
    container = _full_container(tmp_path)
    try:
        with pytest.raises(QueueFullError):
            schedule_ocr_pipeline(BackgroundTasks(), container, [], "pdf")
    finally:
        container.close()


def test_resume_rejected_when_queue_full(tmp_path):
    container = _full_container(tmp_path)
    try:
        with pytest.raises(QueueFullError):
            resume_task("t1", BackgroundTasks(), container)
    finally:
        container.close()


def test_below_cap_still_accepts_submissions(tmp_path):
    container = Container(settings_for(tmp_path))
    try:
        for _ in range(MAX_ACTIVE_BATCHES - 1):
            container.executor.deferred(lambda: None)
        # 未达上限：放行到后续校验（空文件列表 → 400），而不是 429。
        with pytest.raises(HTTPException) as raised:
            schedule_conversions(BackgroundTasks(), container, [], "txt")
        assert raised.value.status_code == 400
    finally:
        container.close()


def test_default_task_store_is_sqlite(tmp_path):
    settings = Settings(tmp_path / "s", tmp_path / "w")
    assert settings.task_store == "sqlite"
    container = Container(settings)
    try:
        assert container._sqlite_tasks is not None
    finally:
        container.close()


def test_json_task_store_is_deprecated_but_still_supported(tmp_path, caplog):
    settings = settings_for(tmp_path, task_store="json")
    with caplog.at_level(logging.WARNING, logger="convert_tool.interfaces.http.container"):
        container = Container(settings)
        try:
            assert isinstance(container._tasks, JsonFileTaskRepository)
        finally:
            container.close()
    assert "任务存储 json 模式已弃用" in caplog.text
