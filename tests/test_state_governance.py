from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from convert_tool.application.use_cases.expiration import PurgeExpiredResultsUseCase
from convert_tool.config.settings import Settings
from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import (
    ConcurrentTaskUpdateError,
    InvalidTaskStateError,
)
from convert_tool.domain.value_objects import Document, FileFormat, TaskStatus
from convert_tool.infrastructure.persistence.in_memory_task_repository import (
    InMemoryTaskRepository,
)
from convert_tool.infrastructure.persistence.json_task_repository import (
    JsonFileTaskRepository,
)
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from convert_tool.interfaces.http import dependencies as deps
from convert_tool.interfaces.http.container import Container

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
OLD = NOW - timedelta(hours=100)


def settings_for(tmp_path: Path) -> Settings:
    return Settings(
        storage_dir=tmp_path / "storage",
        web_dir=tmp_path / "web",
        open_browser=False,
    )


def new_task(task_id: str = "t1", now: datetime = NOW) -> ConversionTask:
    return ConversionTask.create(
        task_id,
        Document("src", "a.txt", FileFormat("txt"), 1),
        FileFormat("docx"),
        now,
    )


def result_for(task_id: str = "t1") -> Document:
    return Document(task_id, "out.docx", FileFormat("docx"), 10)


def test_converge_is_the_single_terminal_transition():
    task = new_task()
    task.start(NOW)
    before = task.version

    assert task.converge(reason="失败", code="task_failed", now=NOW) is True
    assert task.status is TaskStatus.FAILED
    assert task.error_code == "task_failed"
    assert task.version == before + 1

    assert task.converge(reason="再次", code="other", now=NOW) is False
    assert task.error_code == "task_failed"
    assert task.version == before + 1
    with pytest.raises(InvalidTaskStateError):
        task.fail("重复", NOW)


def test_terminal_guards_reject_stage_and_artifact_writes():
    task = new_task()
    task.start(NOW)
    task.complete(result_for(), NOW)

    for action in (
        lambda: task.set_stages((("a", "甲"),), NOW),
        lambda: task.begin_stage("a", NOW),
        lambda: task.add_artifact(result_for(), NOW),
        lambda: task.request_cancel(NOW),
    ):
        with pytest.raises(InvalidTaskStateError):
            action()


def test_interrupt_is_idempotent_on_terminal_task():
    task = new_task()
    task.set_stages((("detect", "检测"),), NOW)
    task.start(NOW)
    task.complete(result_for(), NOW)
    stages_before = task.stages

    task.interrupt("重启", NOW)

    assert task.status is TaskStatus.COMPLETED
    assert task.stages == stages_before
    assert task.error is None


def test_expire_result_goes_through_converge():
    task = new_task()
    task.start(NOW)
    task.complete(result_for(), NOW)

    completed_at = task.updated_at
    assert task.expire_result(NOW) is True
    assert task.status is TaskStatus.EXPIRED
    assert task.result is None
    assert task.error_code == "result_expired"
    assert task.updated_at == completed_at
    assert task.progress == 100
    assert task.expire_result(NOW) is False


def test_version_increments_on_every_transition():
    task = new_task()
    assert task.version == 0
    task.start(NOW)
    assert task.version == 1
    task.advance(50, NOW)
    assert task.version == 2
    task.complete(result_for(), NOW)
    assert task.version == 3


def test_version_survives_persistence_roundtrip(tmp_path):
    repository = JsonFileTaskRepository(tmp_path / "tasks.json")
    task = new_task()
    task.start(NOW)
    repository.add(task)

    assert repository.get("t1").version == 1
    assert JsonFileTaskRepository(tmp_path / "tasks.json").get("t1").version == 1


def test_repository_cas_rejects_stale_snapshot():
    repository = InMemoryTaskRepository()
    task = new_task()
    repository.add(task)
    first = repository.get("t1")
    second = repository.get("t1")

    first.start(NOW)
    repository.update(first, expected_version=0)
    second.start(NOW)
    with pytest.raises(ConcurrentTaskUpdateError):
        repository.update(second, expected_version=0)

    assert repository.get("t1").status is TaskStatus.RUNNING
    assert repository.get("t1").progress == 5


def test_repository_purge_removes_only_listed_ids():
    repository = InMemoryTaskRepository()
    for task_id in ("t1", "t2", "t3"):
        repository.add(new_task(task_id))

    assert repository.purge(["t1", "t3"]) == 2
    assert [item.id for item in repository.list_all()] == ["t2"]
    assert repository.purge(["missing"]) == 0


def test_retention_deletes_stale_terminal_metadata(tmp_path):
    storage = LocalFileStorage(tmp_path)
    tasks = InMemoryTaskRepository()
    old = new_task("old", OLD)
    old.start(OLD)
    old.complete(result_for("old"), OLD)
    fresh = new_task("fresh")
    fresh.start(NOW)
    fresh.complete(result_for("fresh"), NOW)
    tasks.add(old)
    tasks.add(fresh)

    cleanup = PurgeExpiredResultsUseCase(
        storage, storage, tasks, lambda: NOW, retention_seconds=72 * 3600
    )
    cleanup.purge_stale(3600, set())

    assert [item.id for item in tasks.list_all()] == ["fresh"]


def test_retention_keeps_non_terminal_tasks(tmp_path):
    storage = LocalFileStorage(tmp_path)
    tasks = InMemoryTaskRepository()
    tasks.add(new_task("pending", OLD))

    PurgeExpiredResultsUseCase(
        storage, storage, tasks, lambda: NOW, retention_seconds=72 * 3600
    ).purge_stale(3600, set())

    assert [item.id for item in tasks.list_all()] == ["pending"]


def test_retention_setting_defaults_and_env(monkeypatch):
    monkeypatch.setenv("CONVERT_TASK_RETENTION_HOURS", "12")
    settings = Settings.from_env()
    assert settings.task_retention_hours == 12.0


def test_endpoint_views_are_typed_not_any():
    assert deps.HealthDep.__args__[0] is deps.HealthView
    assert deps.HealthDep.__args__[0] is not Any
    assert issubclass(deps.HealthView, object)
    assert len(deps.ENDPOINT_VIEWS) == 14


def test_validate_endpoints_passes_for_real_container(tmp_path):
    container = Container(settings_for(tmp_path))
    try:
        deps.validate_endpoints(container.api)
    finally:
        container.close()


def test_validate_endpoints_fails_fast_on_unknown_field(tmp_path, monkeypatch):
    @dataclass(frozen=True)
    class BrokenView:
        missing_field: object

    monkeypatch.setattr(
        deps, "ENDPOINT_VIEWS", deps.ENDPOINT_VIEWS + (BrokenView,)
    )
    container = Container(settings_for(tmp_path))
    try:
        with pytest.raises(RuntimeError, match="missing_field"):
            deps.validate_endpoints(container.api)
    finally:
        container.close()
