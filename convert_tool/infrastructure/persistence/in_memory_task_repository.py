from __future__ import annotations

import copy
import threading

from convert_tool.domain.entities import ConversionTask


class InMemoryTaskRepository:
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

    def update(self, task: ConversionTask) -> None:
        with self._lock:
            self._items[task.id] = copy.deepcopy(task)

    def list_all(self) -> list[ConversionTask]:
        with self._lock:
            return [copy.deepcopy(task) for task in self._items.values()]
