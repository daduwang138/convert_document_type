from __future__ import annotations

import copy
import json
import os
import threading
from collections.abc import Sequence
from pathlib import Path

from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import ConcurrentTaskUpdateError

from .serialization import task_from_dict, task_to_dict


class JsonFileTaskRepository:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._items: dict[str, ConversionTask] = {}
        if self._path.exists():
            try:
                payload = json.loads(self._path.read_text(encoding="utf-8"))
                self._items = {item["id"]: task_from_dict(item) for item in payload}
            except (OSError, ValueError, KeyError, TypeError):
                self._items = {}

    def _flush(self) -> None:
        payload = [task_to_dict(task) for task in self._items.values()]
        temporary = self._path.with_name(f"{self._path.name}.tmp")
        try:
            temporary.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            os.replace(temporary, self._path)
        except Exception:
            temporary.unlink(missing_ok=True)
            raise

    def add(self, task: ConversionTask) -> None:
        with self._lock:
            self._items[task.id] = copy.deepcopy(task)
            self._flush()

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
            self._flush()

    def purge(self, task_ids) -> int:
        with self._lock:
            removed = 0
            for task_id in set(task_ids):
                if self._items.pop(task_id, None) is not None:
                    removed += 1
            if removed:
                self._flush()
            return removed

    def list_all(self) -> list[ConversionTask]:
        with self._lock:
            return [copy.deepcopy(task) for task in self._items.values()]

    def list_by_ids(self, task_ids: Sequence[str]) -> list[ConversionTask]:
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
