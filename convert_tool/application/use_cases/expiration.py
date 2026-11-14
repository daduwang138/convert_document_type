from __future__ import annotations

from datetime import datetime
from typing import Callable

from convert_tool.domain.ports import BlobCleaner, TaskRepository, UploadStore
from convert_tool.domain.value_objects import TaskStatus

Clock = Callable[[], datetime]


class PurgeExpiredResultsUseCase:
    def __init__(
        self,
        cleaner: BlobCleaner,
        store: UploadStore,
        tasks: TaskRepository,
        clock: Clock,
    ) -> None:
        self._cleaner = cleaner
        self._store = store
        self._tasks = tasks
        self._clock = clock

    def purge_stale(
        self, max_age_seconds: float, protected_ids: set[str] | None = None
    ) -> int:
        removed = self._cleaner.purge_stale(max_age_seconds, protected_ids)
        for task in self._tasks.list_all():
            if task.status is not TaskStatus.COMPLETED or task.result is None:
                continue
            if self._store.exists(task.result):
                continue
            if task.expire_result(self._clock()):
                self._tasks.update(task)
        return removed
