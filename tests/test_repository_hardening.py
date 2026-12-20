"""任务仓储的写入保护与损坏恢复。"""

from __future__ import annotations

import json
import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest

from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import StorageError
from convert_tool.domain.value_objects import Document, FileFormat
from convert_tool.infrastructure.persistence.json_task_repository import (
    JsonFileTaskRepository,
)
from convert_tool.infrastructure.persistence.serialization import task_to_dict
from convert_tool.infrastructure.persistence.sqlite_task_repository import (
    SqliteTaskRepository,
)
from tests.conftest import NOW
from tests.fixtures.in_memory_task_repository import InMemoryTaskRepository


def task(task_id: str) -> ConversionTask:
    return ConversionTask.create(
        task_id, Document("src", "a.txt", FileFormat("txt"), 1), FileFormat("pdf"), NOW
    )


def test_sqlite_add_rejects_duplicate_id(tmp_path):
    repository = SqliteTaskRepository(tmp_path / "tasks.sqlite3")
    original = task("t1")
    original.start(NOW)
    repository.add(original)
    try:
        with pytest.raises(StorageError, match="t1"):
            repository.add(task("t1"))

        # 已有任务保持原样，不能被后来的同 id 写入覆盖。
        stored = repository.get("t1")
        assert stored.status.value == "running"
        assert stored.version == original.version
    finally:
        repository.close()


def test_json_add_rejects_duplicate_id(tmp_path):
    repository = JsonFileTaskRepository(tmp_path / "tasks.json")
    original = task("t1")
    original.start(NOW)
    repository.add(original)
    with pytest.raises(StorageError, match="t1"):
        repository.add(task("t1"))
    # 已有任务保持原样，与 SQLite 仓储行为一致。
    assert repository.get("t1").status.value == "running"


def test_corrupt_json_file_is_backed_up_not_silently_overwritten(tmp_path):
    path = tmp_path / "tasks.json"
    path.write_text("{not valid json", encoding="utf-8")

    repository = JsonFileTaskRepository(path)
    repository.add(task("t1"))

    backup = tmp_path / "tasks.json.corrupt"
    assert backup.read_text(encoding="utf-8") == "{not valid json"
    assert [item["id"] for item in json.loads(path.read_text(encoding="utf-8"))] == ["t1"]


def test_unreadable_json_file_is_left_in_place(tmp_path, monkeypatch):
    path = tmp_path / "tasks.json"
    path.write_text("[]", encoding="utf-8")

    def deny_read(self, *args, **kwargs):
        raise PermissionError("file is locked")

    monkeypatch.setattr(Path, "read_text", deny_read)
    repository = JsonFileTaskRepository(path)

    # 读不到不代表文件损坏：原文件必须原样保留，也不能被当成损坏文件挪走。
    assert repository.count() == 0
    assert path.exists()
    assert not (tmp_path / "tasks.json.corrupt").exists()


def _legacy_database(path: Path, tasks: list[ConversionTask]) -> None:
    """按加 `created_at` 列之前的表结构建库，模拟升级后首次启动。"""
    connection = sqlite3.connect(path)
    connection.execute(
        "CREATE TABLE tasks (id TEXT PRIMARY KEY, version INTEGER NOT NULL, "
        "payload TEXT NOT NULL, updated_at REAL NOT NULL)"
    )
    for index, item in enumerate(tasks):
        connection.execute(
            "INSERT INTO tasks(id, version, payload, updated_at) VALUES (?, ?, ?, ?)",
            (
                item.id,
                item.version,
                json.dumps(task_to_dict(item), ensure_ascii=False),
                1000 - index,
            ),
        )
    connection.commit()
    connection.close()


def test_sqlite_list_recent_selects_newest_created_after_schema_upgrade(tmp_path):
    path = tmp_path / "tasks.sqlite3"
    older = task("older")
    newer = ConversionTask.create(
        "newer",
        Document("src", "a.txt", FileFormat("txt"), 1),
        FileFormat("pdf"),
        NOW + timedelta(hours=1),
    )
    # 旧库里 created 更早的任务反而 updated_at 最新：首屏应按创建时间取页。
    _legacy_database(path, [older, newer])

    repository = SqliteTaskRepository(path)
    try:
        assert [item.id for item in repository.list_recent(1)] == ["newer"]
        # 迁移只补列，不改任务内容。
        assert repository.get("older").version == older.version
    finally:
        repository.close()


def test_sqlite_long_id_lists_are_queried_in_chunks(tmp_path):
    repository = SqliteTaskRepository(tmp_path / "tasks.sqlite3")
    # 超过 SQLite 常见的单语句 999 个绑定变量上限。
    ids = [f"t{index:05d}" for index in range(1205)]
    try:
        for task_id in ids:
            repository.add(task(task_id))

        assert len(repository.list_by_ids(ids)) == 1205
        assert repository.purge(ids) == 1205
        assert repository.count() == 0
    finally:
        repository.close()


@pytest.mark.parametrize("store", ["json", "sqlite", "memory"])
def test_list_recent_means_newest_created_in_every_store(tmp_path, store):
    older = task("older")
    newer = ConversionTask.create(
        "newer",
        Document("src", "a.txt", FileFormat("txt"), 1),
        FileFormat("pdf"),
        NOW + timedelta(hours=1),
    )
    if store == "json":
        repository = JsonFileTaskRepository(tmp_path / "tasks.json")
    elif store == "sqlite":
        repository = SqliteTaskRepository(tmp_path / "tasks.sqlite3")
    else:
        repository = InMemoryTaskRepository()
    older.start(NOW)  # 让「更早创建」的任务拥有更晚的更新时间
    repository.add(older)
    repository.add(newer)
    try:
        assert [item.id for item in repository.list_recent(1)] == ["newer"]
    finally:
        if store == "sqlite":
            repository.close()
