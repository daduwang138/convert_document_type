from __future__ import annotations

import pytest

from convert_tool.application.use_cases.recovery import (
    INTERRUPTION_MESSAGE,
    RecoverInterruptedTasksUseCase,
)
from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.value_objects import Document, FileFormat, TaskStatus
from convert_tool.infrastructure.concurrency import (
    InstanceAlreadyRunningError,
    SingleInstanceGuard,
)
from convert_tool.infrastructure.persistence import json_task_repository as repository_module
from convert_tool.infrastructure.persistence.json_task_repository import (
    JsonFileTaskRepository,
)
from convert_tool.infrastructure.persistence.sqlite_task_repository import (
    SqliteTaskRepository,
)
from convert_tool.interfaces.http.container import Container
from tests.conftest import NOW, settings_for


def task(task_id: str) -> ConversionTask:
    return ConversionTask.create(
        task_id,
        Document("s", "a.txt", FileFormat("txt"), 1),
        FileFormat("docx"),
        NOW,
    )


def test_atomic_flush_preserves_file_on_replace_failure(tmp_path, monkeypatch):
    path = tmp_path / "tasks.json"
    repository = JsonFileTaskRepository(path)
    repository.add(task("a"))
    original = path.read_text(encoding="utf-8")

    def failing_replace(source, destination):
        raise OSError("模拟磁盘写入失败")

    monkeypatch.setattr(repository_module.os, "replace", failing_replace)
    with pytest.raises(OSError):
        repository.add(task("b"))

    assert path.read_text(encoding="utf-8") == original
    assert not (tmp_path / "tasks.json.tmp").exists()


def test_atomic_flush_leaves_no_temp_file(tmp_path):
    path = tmp_path / "tasks.json"
    repository = JsonFileTaskRepository(path)
    repository.add(task("a"))
    repository.add(task("b"))

    assert path.exists()
    assert not (tmp_path / "tasks.json.tmp").exists()
    assert len(JsonFileTaskRepository(path).list_all()) == 2


def test_guard_blocks_second_instance(tmp_path):
    path = tmp_path / "instance.lock"
    first = SingleInstanceGuard(path)
    first.acquire()
    second = SingleInstanceGuard(path)

    with pytest.raises(InstanceAlreadyRunningError, match="已有实例"):
        second.acquire()

    first.release()
    with second:
        assert second.locked


def test_guard_allows_different_storage_dirs(tmp_path):
    with SingleInstanceGuard(tmp_path / "a" / "instance.lock") as first:
        with SingleInstanceGuard(tmp_path / "b" / "instance.lock") as second:
            assert first.locked and second.locked


def test_recovery_marks_interrupted_tasks_failed(tmp_path):
    repository = JsonFileTaskRepository(tmp_path / "tasks.json")
    repository.add(task("pending"))
    running = task("running")
    running.start(NOW)
    repository.add(running)
    completed = task("completed")
    completed.start(NOW)
    completed.complete(Document("r", "c.docx", FileFormat("docx"), 1), NOW)
    repository.add(completed)

    count = RecoverInterruptedTasksUseCase(repository, lambda: NOW).execute()

    assert count == 2
    assert repository.get("pending").status is TaskStatus.FAILED
    assert repository.get("running").status is TaskStatus.FAILED
    assert INTERRUPTION_MESSAGE in repository.get("running").error
    assert repository.get("completed").status is TaskStatus.COMPLETED


def test_container_recovers_interrupted_tasks_on_startup(tmp_path):
    settings = settings_for(tmp_path)
    repository = JsonFileTaskRepository(settings.storage_dir / "tasks.json")
    running = task("t1")
    running.start(NOW)
    repository.add(running)

    container = Container(settings)
    container.start()
    try:
        snapshot = container.query_tasks.execute(["t1"])[0]
        assert snapshot.status == "failed"
        assert "重启" in (snapshot.error or "")
    finally:
        container.close()


def test_container_migrates_legacy_tasks_idempotently_after_partial_failure(tmp_path):
    settings = settings_for(tmp_path)
    legacy = JsonFileTaskRepository(settings.storage_dir / "tasks.json")
    legacy.add(task("t1"))
    legacy.add(task("t2"))
    # 模拟上次迁移中途中断：SQLite 里已有部分任务。
    sqlite = SqliteTaskRepository(settings.storage_dir / "tasks.sqlite3")
    sqlite.add(task("t2"))
    sqlite.close()

    container = Container(settings)
    container.start()
    try:
        snapshots = container.query_tasks.execute(None)
        assert sorted(item.id for item in snapshots) == ["t1", "t2"]
    finally:
        container.close()


def test_second_container_with_same_storage_is_rejected(tmp_path):
    settings = settings_for(tmp_path)
    first = Container(settings)
    first.start()
    try:
        with pytest.raises(InstanceAlreadyRunningError):
            Container(settings).start()
    finally:
        first.close()


def test_container_close_releases_instance_lock(tmp_path):
    settings = settings_for(tmp_path)
    first = Container(settings)
    first.start()
    first.close()
    second = Container(settings)
    second.start()
    second.close()
