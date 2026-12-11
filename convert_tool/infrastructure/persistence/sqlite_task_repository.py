from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Sequence
from pathlib import Path

from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import ConcurrentTaskUpdateError

from .serialization import task_from_dict, task_to_dict


class SqliteTaskRepository:
    """SQLite 任务仓储：写入 O(1)，CAS 由 UPDATE ... WHERE version 保证。

    与 `JsonFileTaskRepository` 实现同一 `TaskRepository` 端口，payload 沿用
    `serialization` 模块定义的 JSON 格式，便于灰度期双向校验与回滚。
    """

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(path, check_same_thread=False, timeout=10.0)
        self._connection.execute("PRAGMA journal_mode=WAL")
        self._connection.execute("PRAGMA busy_timeout=5000")
        self._connection.execute(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY,
                version INTEGER NOT NULL,
                payload TEXT NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        self._connection.commit()
        self._lock = threading.RLock()

    def _serialize(self, task: ConversionTask) -> str:
        return json.dumps(task_to_dict(task), ensure_ascii=False)

    def add(self, task: ConversionTask) -> None:
        with self._lock:
            self._connection.execute(
                "INSERT OR REPLACE INTO tasks(id, version, payload, updated_at) "
                "VALUES (?, ?, ?, ?)",
                (task.id, task.version, self._serialize(task), time.time()),
            )
            self._connection.commit()

    def get(self, task_id: str) -> ConversionTask | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT payload FROM tasks WHERE id = ?", (task_id,)
            ).fetchone()
        return task_from_dict(json.loads(row[0])) if row else None

    def update(self, task: ConversionTask, expected_version: int | None = None) -> None:
        payload = self._serialize(task)
        with self._lock:
            if expected_version is None:
                cursor = self._connection.execute(
                    "UPDATE tasks SET payload = ?, version = ?, updated_at = ? WHERE id = ?",
                    (payload, task.version, time.time(), task.id),
                )
            else:
                cursor = self._connection.execute(
                    "UPDATE tasks SET payload = ?, version = ?, updated_at = ? "
                    "WHERE id = ? AND version = ?",
                    (payload, task.version, time.time(), task.id, expected_version),
                )
            self._connection.commit()
            if cursor.rowcount != 1:
                raise ConcurrentTaskUpdateError(f"任务 {task.id} 已被其他操作更新，请重试")

    def purge(self, task_ids: Sequence[str]) -> int:
        unique = set(task_ids)
        if not unique:
            return 0
        with self._lock:
            placeholders = ",".join("?" for _ in unique)
            cursor = self._connection.execute(
                f"DELETE FROM tasks WHERE id IN ({placeholders})", tuple(unique)
            )
            self._connection.commit()
            return cursor.rowcount

    def list_all(self) -> list[ConversionTask]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT payload FROM tasks ORDER BY updated_at DESC"
            ).fetchall()
        return [task_from_dict(json.loads(row[0])) for row in rows]

    def list_by_ids(self, task_ids: Sequence[str]) -> list[ConversionTask]:
        wanted = tuple(dict.fromkeys(task_ids))
        if not wanted:
            return []
        placeholders = ",".join("?" for _ in wanted)
        with self._lock:
            rows = self._connection.execute(
                f"SELECT payload FROM tasks WHERE id IN ({placeholders})", wanted
            ).fetchall()
        return [task_from_dict(json.loads(row[0])) for row in rows]

    def list_recent(self, limit: int) -> list[ConversionTask]:
        # 只反序列化一页，避免首屏加载全部历史任务；updated_at 近似最近活动，
        # 再按 created_at 精排以复用列表的排序契约。
        with self._lock:
            rows = self._connection.execute(
                "SELECT payload FROM tasks ORDER BY updated_at DESC LIMIT ?", (limit,)
            ).fetchall()
        tasks = [task_from_dict(json.loads(row[0])) for row in rows]
        return sorted(tasks, key=lambda item: item.created_at, reverse=True)

    def count(self) -> int:
        with self._lock:
            return int(self._connection.execute("SELECT COUNT(*) FROM tasks").fetchone()[0])

    def close(self) -> None:
        with self._lock:
            self._connection.close()
