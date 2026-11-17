from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta

from convert_tool.domain.exceptions import ConcurrentTaskUpdateError
from convert_tool.domain.ports import BlobCleaner, TaskRepository, UploadStore
from convert_tool.domain.value_objects import TaskStatus

Clock = Callable[[], datetime]

logger = logging.getLogger(__name__)


class PurgeExpiredResultsUseCase:
    def __init__(
        self,
        cleaner: BlobCleaner,
        store: UploadStore,
        tasks: TaskRepository,
        clock: Clock,
        retention_seconds: float = 72 * 3600,
    ) -> None:
        self._cleaner = cleaner
        self._store = store
        self._tasks = tasks
        self._clock = clock
        self._retention_seconds = retention_seconds

    def purge_stale(self, max_age_seconds: float, protected_ids: set[str] | None = None) -> int:
        removed_blobs = self._cleaner.purge_stale(max_age_seconds, protected_ids)
        now = self._clock()
        cutoff_ts = (now - timedelta(seconds=self._retention_seconds)).timestamp()
        stale: list[tuple[str, int]] = []

        try:
            for task in self._tasks.list_all():
                if task.status not in TaskStatus.terminal():
                    continue
                if task.updated_at.timestamp() < cutoff_ts:
                    stale.append((task.id, task.version))
                    continue
                if task.status is TaskStatus.COMPLETED and task.result is not None:
                    if self._store.exists(task.result):
                        continue
                    expected = task.version
                    if task.expire_result(now):
                        try:
                            self._tasks.update(task, expected_version=expected)
                        except ConcurrentTaskUpdateError:
                            logger.info(
                                "任务 %s 在清理期间被并发更新，跳过本轮过期收敛",
                                task.id,
                            )
        finally:
            try:
                # 删除前复核：任务可能在遍历到清理之间被「续传」等操作更新，
                # 此时版本已变化或已回到非终态，必须跳过以免误删。
                purge_ids = [
                    task_id
                    for task_id, version in stale
                    if (current := self._tasks.get(task_id)) is not None
                    and current.version == version
                    and current.status in TaskStatus.terminal()
                ]
                skipped = len(stale) - len(purge_ids)
                if skipped:
                    logger.info("跳过 %d 条在清理期间被更新的任务元数据", skipped)
                removed_tasks = self._tasks.purge(purge_ids)
                if removed_tasks:
                    logger.info("清理 %d 条超过保留窗口的任务元数据", removed_tasks)
            except Exception:
                logger.exception("清理任务元数据失败")
        return removed_blobs
