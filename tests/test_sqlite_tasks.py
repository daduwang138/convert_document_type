from __future__ import annotations

from datetime import UTC, datetime

import pytest

from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import ConcurrentTaskUpdateError
from convert_tool.domain.value_objects import Document, FileFormat, TaskStatus
from convert_tool.infrastructure.persistence.sqlite_task_repository import (
    SqliteTaskRepository,
)


def _task(task_id: str = "t1", version: int = 0) -> ConversionTask:
    now = datetime.now(UTC)
    return ConversionTask(
        id=task_id,
        source=Document("abc", "a.pdf", FileFormat("pdf"), 10),
        target_format=FileFormat("txt"),
        created_at=now,
        updated_at=now,
        status=TaskStatus.PENDING,
        progress=0,
        version=version,
    )


def test_round_trip(tmp_path):
    repository = SqliteTaskRepository(tmp_path / "tasks.sqlite3")
    task = _task()

    repository.add(task)
    loaded = repository.get("t1")

    assert loaded is not None
    assert loaded.id == task.id
    assert loaded.version == 0
    assert loaded.source.name == "a.pdf"


def test_persistence_across_instances(tmp_path):
    path = tmp_path / "tasks.sqlite3"
    SqliteTaskRepository(path).add(_task())

    assert len(SqliteTaskRepository(path).list_all()) == 1


def test_list_by_ids_ignores_unknown_and_duplicates(tmp_path):
    repository = SqliteTaskRepository(tmp_path / "tasks.sqlite3")
    repository.add(_task("a"))
    repository.add(_task("b"))

    assert [task.id for task in repository.list_by_ids(["b", "missing", "b"])] == ["b"]
    assert repository.list_by_ids([]) == []


def test_list_recent_and_count(tmp_path):
    repository = SqliteTaskRepository(tmp_path / "tasks.sqlite3")
    for index in range(3):
        repository.add(_task(f"t{index}"))

    assert repository.count() == 3
    assert repository.list_recent(0) == []
    recent = repository.list_recent(2)
    assert len(recent) == 2
    assert {task.id for task in recent} <= {"t0", "t1", "t2"}


def test_cas_conflict(tmp_path):
    repository = SqliteTaskRepository(tmp_path / "tasks.sqlite3")
    repository.add(_task())
    repository.update(_task(version=1), expected_version=0)

    with pytest.raises(ConcurrentTaskUpdateError):
        repository.update(_task(version=2), expected_version=0)


def test_expected_version_zero_is_not_treated_as_missing(tmp_path):
    repository = SqliteTaskRepository(tmp_path / "tasks.sqlite3")
    repository.add(_task())

    repository.update(_task(version=1), expected_version=0)

    assert repository.get("t1").version == 1


def test_purge(tmp_path):
    repository = SqliteTaskRepository(tmp_path / "tasks.sqlite3")
    repository.add(_task("a"))
    repository.add(_task("b"))

    assert repository.purge(["a", "missing"]) == 1
    assert [item.id for item in repository.list_all()] == ["b"]


def test_write_scales_with_updated_task_not_total_count(tmp_path):
    """写入量不与任务总数成正比：100 个任务时单次 update 仍只写一行。"""
    repository = SqliteTaskRepository(tmp_path / "tasks.sqlite3")
    for index in range(100):
        repository.add(_task(f"t{index}"))

    repository.update(_task("t50", version=1), expected_version=0)

    row = repository._connection.execute(
        "SELECT version, length(payload) FROM tasks WHERE id = ?", ("t50",)
    ).fetchone()
    assert row[0] == 1
    assert row[1] < 2000
