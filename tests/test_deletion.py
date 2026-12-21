"""MFQ · 任务删除：终态校验、blob 回收与批量整批语义。"""

from __future__ import annotations

import pytest

from convert_tool.application.use_cases.deletion import DeleteTasksUseCase
from convert_tool.domain.exceptions import InvalidTaskStateError, TaskNotFoundError
from convert_tool.domain.value_objects import Document, FileFormat
from tests.conftest import NOW
from tests.fixtures.in_memory_task_repository import InMemoryTaskRepository


class TrackingStorage:
    def __init__(self) -> None:
        self.discarded: list[str] = []

    def discard(self, document: Document) -> None:
        self.discarded.append(document.file_id)


def source(task_id: str) -> Document:
    return Document(f"src-{task_id}", "a.txt", FileFormat("txt"), 1)


def completed(task_id: str, result_id: str | None = None) -> object:
    from convert_tool.domain.entities import ConversionTask

    task = ConversionTask.create(task_id, source(task_id), FileFormat("pdf"), NOW)
    task.start(NOW)
    task.complete(Document(result_id or task_id, "out.pdf", FileFormat("pdf"), 2), NOW)
    return task


def test_delete_removes_task_and_recycles_blobs():
    tasks = InMemoryTaskRepository()
    tasks.add(completed("t1"))
    storage = TrackingStorage()

    removed = DeleteTasksUseCase(tasks, storage).execute(("t1",))

    assert removed == 1
    assert tasks.get("t1") is None
    assert set(storage.discarded) == {"src-t1", "t1"}


def test_delete_rejects_running_task_without_side_effects():
    from convert_tool.domain.entities import ConversionTask

    tasks = InMemoryTaskRepository()
    running = ConversionTask.create("t1", source("t1"), FileFormat("pdf"), NOW)
    running.start(NOW)
    tasks.add(running)
    tasks.add(completed("t2"))
    storage = TrackingStorage()

    with pytest.raises(InvalidTaskStateError, match="先取消"):
        DeleteTasksUseCase(tasks, storage).execute(("t2", "t1"))

    assert tasks.get("t1") is not None and tasks.get("t2") is not None
    assert storage.discarded == []


def test_delete_rejects_missing_task():
    tasks = InMemoryTaskRepository()
    with pytest.raises(TaskNotFoundError):
        DeleteTasksUseCase(tasks, TrackingStorage()).execute(("missing",))


def test_delete_batch_deduplicates_ids():
    tasks = InMemoryTaskRepository()
    tasks.add(completed("a"))
    tasks.add(completed("b"))
    storage = TrackingStorage()

    removed = DeleteTasksUseCase(tasks, storage).execute(("a", "b", "a"))

    assert removed == 2
    assert len(storage.discarded) == 4  # 两个任务 × (source + result)


def test_delete_releases_artifacts():
    from convert_tool.domain.entities import ConversionTask

    task = ConversionTask.create("t1", source("t1"), FileFormat("pdf"), NOW)
    task.start(NOW)
    task.add_artifact(Document("artifact-1", "art.txt", FileFormat("txt"), 1), NOW)
    task.complete(Document("t1", "out.pdf", FileFormat("pdf"), 2), NOW)
    tasks = InMemoryTaskRepository()
    tasks.add(task)
    storage = TrackingStorage()

    DeleteTasksUseCase(tasks, storage).execute(("t1",))

    assert "artifact-1" in storage.discarded


def test_delete_routes_delegate_to_use_case(tmp_path):
    from convert_tool.interfaces.http.container import Container
    from convert_tool.interfaces.http.routers import delete_task, delete_tasks
    from tests.conftest import settings_for

    container = Container(settings_for(tmp_path))
    try:
        container._tasks.add(completed("t1"))
        container._tasks.add(completed("t2"))
        assert delete_task("t1", container.api).deleted == 1
        assert delete_tasks(container.api, ids="t2").deleted == 1
        assert container._tasks.get("t1") is None
        assert container._tasks.get("t2") is None
    finally:
        container.close()


@pytest.mark.parametrize("backend", ["memory", "json", "sqlite"])
def test_purge_terminal_versions_requires_matching_version(tmp_path, backend):
    from convert_tool.infrastructure.persistence.json_task_repository import (
        JsonFileTaskRepository,
    )
    from convert_tool.infrastructure.persistence.sqlite_task_repository import (
        SqliteTaskRepository,
    )

    if backend == "memory":
        repo = InMemoryTaskRepository()
        close = lambda: None  # noqa: E731
    elif backend == "json":
        repo = JsonFileTaskRepository(tmp_path / "tasks.json")
        close = lambda: None  # noqa: E731
    else:
        sqlite_repo = SqliteTaskRepository(tmp_path / "tasks.sqlite3")
        repo = sqlite_repo
        close = sqlite_repo.close

    try:
        done = completed("done")
        active = completed("active")
        repo.add(done)
        repo.add(active)

        stale_version = active.version + 100
        assert (
            repo.purge_terminal_versions([("done", done.version), ("active", stale_version)])
            is False
        )
        assert repo.get("done") is not None  # 整批回滚
        assert repo.get("active") is not None

        assert repo.purge_terminal_versions([("done", done.version)]) is True
        assert repo.get("done") is None
        assert repo.get("active") is not None
    finally:
        close()


def test_delete_rejects_when_task_changes_during_delete():
    class RacingRepository(InMemoryTaskRepository):
        def purge_terminal_versions(self, versions):
            task = self.get("t1")
            expected = task.version
            task.requeue(NOW)
            self.update(task, expected_version=expected)
            return super().purge_terminal_versions(versions)

    def failed(task_id: str):
        from convert_tool.domain.entities import ConversionTask

        task = ConversionTask.create(task_id, source(task_id), FileFormat("pdf"), NOW)
        task.start(NOW)
        task.fail("模拟失败", NOW)
        return task

    tasks = RacingRepository()
    tasks.add(failed("t1"))
    storage = TrackingStorage()

    with pytest.raises(InvalidTaskStateError, match="发生变化"):
        DeleteTasksUseCase(tasks, storage).execute(("t1",))

    assert tasks.get("t1") is not None
    assert tasks.get("t1").status.value == "pending"
    assert storage.discarded == []
