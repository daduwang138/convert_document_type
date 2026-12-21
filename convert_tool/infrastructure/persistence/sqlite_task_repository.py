from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path

from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import ConcurrentTaskUpdateError, StorageError
from convert_tool.domain.value_objects import TaskStatus

from .serialization import task_from_dict, task_to_dict

# IN 列表按此大小分片：SQLite 对单条语句的绑定变量数有上限，超长 id 列表会直接报错。
_IN_CHUNK = 500


def _in_chunks(values: Sequence[str]) -> Iterator[tuple[str, ...]]:
    for start in range(0, len(values), _IN_CHUNK):
        yield tuple(values[start : start + _IN_CHUNK])


class SqliteTaskRepository:
    """SQLite 任务仓储：写入 O(1)，CAS 由 UPDATE ... WHERE version 保证。

    与 `JsonFileTaskRepository` 实现同一 `TaskRepository` 端口，payload 沿用
    `serialization` 模块定义的 JSON 格式，便于灰度期双向校验与回滚。
    """

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(path, check_same_thread=False, timeout=10.0)
        self._connection.execute("PRAGMA journal_mode=WAL")
        # WAL 下 NORMAL 足够：进程崩溃不丢已提交事务，只有断电才可能丢最后几次提交；
        # 任务进度写入频繁，默认 FULL 的逐次 fsync 没有必要。
        self._connection.execute("PRAGMA synchronous=NORMAL")
        self._connection.execute("PRAGMA busy_timeout=10000")  # 与 connect(timeout=10.0) 一致
        self._connection.execute(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY,
                version INTEGER NOT NULL,
                payload TEXT NOT NULL,
                updated_at REAL NOT NULL,
                created_at REAL NOT NULL DEFAULT 0
            )
            """
        )
        self._backfill_created_at()
        self._connection.commit()
        self._lock = threading.RLock()

    def _backfill_created_at(self) -> None:
        """旧库补列：`list_recent` 按创建时间取页，存量行从 payload 回填该列。"""
        columns = {row[1] for row in self._connection.execute("PRAGMA table_info(tasks)")}
        if "created_at" in columns:
            return
        self._connection.execute("ALTER TABLE tasks ADD COLUMN created_at REAL NOT NULL DEFAULT 0")
        # 先取全量再更新：不依赖 SQLite 在遍历游标时修改同一张表的迭代稳定性。
        rows = self._connection.execute("SELECT id, payload FROM tasks").fetchall()
        for task_id, payload in rows:
            try:
                stamp = datetime.fromisoformat(json.loads(payload)["created_at"]).timestamp()
            except (KeyError, TypeError, ValueError):
                stamp = 0.0
            self._connection.execute(
                "UPDATE tasks SET created_at = ? WHERE id = ?", (stamp, task_id)
            )

    def _serialize(self, task: ConversionTask) -> str:
        return json.dumps(task_to_dict(task), ensure_ascii=False)

    def add(self, task: ConversionTask) -> None:
        with self._lock:
            # 不用 INSERT OR REPLACE：同一 id 重复写入属于内部错误，不能静默覆盖已有任务。
            try:
                self._connection.execute(
                    "INSERT INTO tasks(id, version, payload, updated_at, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (
                        task.id,
                        task.version,
                        self._serialize(task),
                        time.time(),
                        task.created_at.timestamp(),
                    ),
                )
                self._connection.commit()
            except sqlite3.IntegrityError as error:
                raise StorageError(f"任务 {task.id} 已存在，拒绝覆盖") from error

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

    def purge_terminal_versions(self, versions: Sequence[tuple[str, int]]) -> bool:
        if not versions:
            return True
        terminal = self._terminal_values()
        placeholders = ",".join("?" for _ in terminal)
        with self._lock:
            try:
                for task_id, version in versions:
                    cursor = self._connection.execute(
                        "DELETE FROM tasks WHERE id = ? AND version = ? "
                        f"AND COALESCE(json_extract(payload, '$.status'), '') IN ({placeholders})",
                        (task_id, version, *terminal),
                    )
                    if cursor.rowcount != 1:
                        self._connection.rollback()
                        return False
                self._connection.commit()
                return True
            except Exception:
                self._connection.rollback()
                raise

    def purge(self, task_ids: Sequence[str]) -> int:
        unique = tuple(set(task_ids))
        if not unique:
            return 0
        removed = 0
        with self._lock:
            for chunk in _in_chunks(unique):
                placeholders = ",".join("?" for _ in chunk)
                cursor = self._connection.execute(
                    f"DELETE FROM tasks WHERE id IN ({placeholders})", chunk
                )
                removed += cursor.rowcount
            self._connection.commit()
        return removed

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
        with self._lock:
            rows: list[tuple[str]] = []
            for chunk in _in_chunks(wanted):
                placeholders = ",".join("?" for _ in chunk)
                rows.extend(
                    self._connection.execute(
                        f"SELECT payload FROM tasks WHERE id IN ({placeholders})", chunk
                    ).fetchall()
                )
        return [task_from_dict(json.loads(row[0])) for row in rows]

    def list_recent(self, limit: int) -> list[ConversionTask]:
        # 只反序列化一页。「最近」指最近创建，与 JSON 仓储及列表的 created_at 倒序一致；
        # created_at 已落为独立列，不必为排序解析全部 payload。
        with self._lock:
            rows = self._connection.execute(
                "SELECT payload FROM tasks ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        tasks = [task_from_dict(json.loads(row[0])) for row in rows]
        return sorted(tasks, key=lambda item: item.created_at, reverse=True)

    def count(self) -> int:
        with self._lock:
            return int(self._connection.execute("SELECT COUNT(*) FROM tasks").fetchone()[0])

    @staticmethod
    def _terminal_values() -> tuple[str, ...]:
        return tuple(sorted(status.value for status in TaskStatus.terminal()))

    def status_counts(self) -> dict[str, int]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT json_extract(payload, '$.status') AS status, COUNT(*) "
                "FROM tasks GROUP BY status"
            ).fetchall()
        return {str(status): int(total) for status, total in rows if status is not None}

    def list_active(self) -> list[ConversionTask]:
        terminal = self._terminal_values()
        placeholders = ",".join("?" for _ in terminal)
        with self._lock:
            rows = self._connection.execute(
                f"SELECT payload FROM tasks WHERE COALESCE(json_extract(payload, '$.status'), '') "
                f"NOT IN ({placeholders})",
                terminal,
            ).fetchall()
        return [task_from_dict(json.loads(row[0])) for row in rows]

    def terminal_versions_before(self, cutoff_ts: float) -> list[tuple[str, int]]:
        terminal = self._terminal_values()
        placeholders = ",".join("?" for _ in terminal)
        cutoff = datetime.fromtimestamp(cutoff_ts, tz=UTC).isoformat()
        with self._lock:
            rows = self._connection.execute(
                f"SELECT id, version FROM tasks WHERE COALESCE(json_extract(payload, '$.status'), '') "
                f"IN ({placeholders}) AND julianday(json_extract(payload, '$.updated_at')) < julianday(?)",
                (*terminal, cutoff),
            ).fetchall()
        return [(str(task_id), int(version)) for task_id, version in rows]

    def completed_since(self, cutoff_ts: float) -> list[ConversionTask]:
        cutoff = datetime.fromtimestamp(cutoff_ts, tz=UTC).isoformat()
        with self._lock:
            rows = self._connection.execute(
                "SELECT payload FROM tasks WHERE json_extract(payload, '$.status') = ? "
                "AND julianday(json_extract(payload, '$.updated_at')) >= julianday(?)",
                (TaskStatus.COMPLETED.value, cutoff),
            ).fetchall()
        return [task_from_dict(json.loads(row[0])) for row in rows]

    def close(self) -> None:
        with self._lock:
            self._connection.close()
