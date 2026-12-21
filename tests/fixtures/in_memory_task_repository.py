from __future__ import annotations

import copy
import threading
from collections.abc import Sequence

from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import ConcurrentTaskUpdateError
from convert_tool.domain.value_objects import TaskStatus


class InMemoryTaskRepository:
    """测试替身：带 CAS 版本检查的线程内仓储。"""

    def __init__(self) -> None:
        self._items: dict[str, ConversionTask] = {}
        self._lock = threading.RLock()

    def add(self, task: ConversionTask) -> None:
        with self._lock:
            self._items[task.id] = copy.deepcopy(task)

    def get(self, task_id: str) -> ConversionTask | None:
        with self._lock:
            task = self._items.get(task_id)
            return copy.deepcopy(task) if task else None

    def update(self, task: ConversionTask, expected_version: int | None = None) -> None:
        with self._lock:
            if expected_version is not None:
                current = self._items.get(task.id)
                if current is None or current.version != expected_version:
                    raise ConcurrentTaskUpdateError(f"任务 {task.id} 已被其他操作更新，请重试")
            self._items[task.id] = copy.deepcopy(task)

    def purge_terminal_versions(self, versions: Sequence[tuple[str, int]]) -> bool:
        if not versions:
            return True
        with self._lock:
            for task_id, version in versions:
                task = self._items.get(task_id)
                if (
                    task is None
                    or task.version != version
                    or task.status not in TaskStatus.terminal()
                ):
                    return False
            for task_id, _ in versions:
                self._items.pop(task_id, None)
            return True

    def purge(self, task_ids) -> int:
        with self._lock:
            removed = 0
            for task_id in set(task_ids):
                if self._items.pop(task_id, None) is not None:
                    removed += 1
            return removed

    def list_all(self) -> list[ConversionTask]:
        with self._lock:
            return [copy.deepcopy(task) for task in self._items.values()]

    def list_by_ids(self, task_ids) -> list[ConversionTask]:
        with self._lock:
            return [
                copy.deepcopy(task)
                for task_id in dict.fromkeys(task_ids)
                if (task := self._items.get(task_id)) is not None
            ]

    def list_recent(self, limit: int) -> list[ConversionTask]:
        with self._lock:
            tasks = sorted(self._items.values(), key=lambda item: item.created_at, reverse=True)
            return [copy.deepcopy(task) for task in tasks[:limit]]

    def count(self) -> int:
        with self._lock:
            return len(self._items)

    def status_counts(self) -> dict[str, int]:
        with self._lock:
            counts: dict[str, int] = {}
            for task in self._items.values():
                key = task.status.value
                counts[key] = counts.get(key, 0) + 1
            return counts

    def list_active(self) -> list[ConversionTask]:
        with self._lock:
            return [
                copy.deepcopy(task)
                for task in self._items.values()
                if task.status not in TaskStatus.terminal()
            ]

    def terminal_versions_before(self, cutoff_ts: float) -> list[tuple[str, int]]:
        with self._lock:
            return [
                (task.id, task.version)
                for task in self._items.values()
                if task.status in TaskStatus.terminal() and task.updated_at.timestamp() < cutoff_ts
            ]

    def completed_since(self, cutoff_ts: float) -> list[ConversionTask]:
        with self._lock:
            return [
                copy.deepcopy(task)
                for task in self._items.values()
                if task.status is TaskStatus.COMPLETED and task.updated_at.timestamp() >= cutoff_ts
            ]
