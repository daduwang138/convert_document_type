"""任务仓储轻量查询：健康统计、保护集合、清理候选均避免全表反序列化。"""

from __future__ import annotations

from datetime import timedelta

import pytest

from convert_tool.application.use_cases.expiration import PurgeExpiredResultsUseCase
from convert_tool.application.use_cases.queries import QueryTasksUseCase
from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.value_objects import Document, FileFormat, TaskStatus
from convert_tool.infrastructure.persistence.json_task_repository import JsonFileTaskRepository
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from convert_tool.infrastructure.persistence.sqlite_task_repository import SqliteTaskRepository
from convert_tool.interfaces.http.container import Container
from convert_tool.interfaces.http.routers import health
from tests.conftest import NOW, settings_for
from tests.fixtures.in_memory_task_repository import InMemoryTaskRepository

OLD = NOW - timedelta(hours=100)


def make_task(task_id: str, now, state: str = "completed") -> ConversionTask:
    task = ConversionTask.create(
        task_id,
        Document(f"src-{task_id}", f"{task_id}.pdf", FileFormat("pdf"), 1),
        FileFormat("txt"),
        now,
    )
    if state == "pending":
        return task
    task.start(now)
    if state == "running":
        return task
    task.complete(Document(task_id, f"{task_id}.txt", FileFormat("txt"), 1), now)
    return task


@pytest.fixture(params=["sqlite", "json", "memory"])
def repository(request, tmp_path):
    if request.param == "sqlite":
        repo = SqliteTaskRepository(tmp_path / "tasks.sqlite3")
        yield repo
        repo.close()
    elif request.param == "json":
        yield JsonFileTaskRepository(tmp_path / "tasks.json")
    else:
        yield InMemoryTaskRepository()


def test_repository_lightweight_queries(repository):
    pending = make_task("pending", NOW, "pending")
    running = make_task("running", NOW, "running")
    old_completed = make_task("old", OLD)
    fresh_completed = make_task("fresh", NOW)
    for task in (pending, running, old_completed, fresh_completed):
        repository.add(task)

    assert repository.status_counts() == {"pending": 1, "running": 1, "completed": 2}
    assert {item.id for item in repository.list_active()} == {"pending", "running"}

    cutoff = (NOW - timedelta(hours=72)).timestamp()
    assert repository.terminal_versions_before(cutoff) == [("old", old_completed.version)]
    assert [item.id for item in repository.completed_since(cutoff)] == ["fresh"]


def test_status_counts_skips_full_scan():
    class SpyRepository(InMemoryTaskRepository):
        def list_all(self):
            raise AssertionError("status_counts 不应全表加载")

    tasks = SpyRepository()
    tasks.add(make_task("a", NOW, "pending"))
    tasks.add(make_task("b", NOW))
    use_case = QueryTasksUseCase(tasks)

    assert use_case.status_counts() == {"pending": 1, "completed": 1}


def test_cleanup_skips_full_scan(tmp_path):
    class NoScanRepository(InMemoryTaskRepository):
        def list_all(self):
            raise AssertionError("清理不应全表加载")

    storage = LocalFileStorage(tmp_path / "storage")
    tasks = NoScanRepository()
    old = make_task("old", OLD)
    fresh = make_task("fresh", NOW)
    tasks.add(old)
    tasks.add(fresh)
    storage.path_of(fresh.result).write_bytes(b"result")

    removed = PurgeExpiredResultsUseCase(
        storage, storage, tasks, lambda: NOW, retention_seconds=72 * 3600
    ).purge_stale(3600, set())

    assert isinstance(removed, int)
    assert tasks.get("old") is None
    assert tasks.get("fresh") is not None
    assert tasks.get("fresh").status is TaskStatus.COMPLETED


def test_health_uses_status_counts(tmp_path):
    container = Container(settings_for(tmp_path))
    try:
        container._tasks.add(make_task("p", NOW, "pending"))
        container._tasks.add(make_task("r", NOW, "running"))
        container._tasks.add(make_task("c", NOW))
        result = health(container)
        assert result.tasks == 3
        assert result.pending == 1
        assert result.running == 1
    finally:
        container.close()
