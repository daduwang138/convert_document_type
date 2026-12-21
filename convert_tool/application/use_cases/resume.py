from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime

from convert_tool.application.dto import TaskSnapshot
from convert_tool.domain.entities import CAS_MAX_RETRIES
from convert_tool.domain.exceptions import (
    ConcurrentTaskUpdateError,
    DomainError,
    InvalidTaskStateError,
    TaskNotFoundError,
)
from convert_tool.domain.ports import TaskRepository, UploadStore
from convert_tool.domain.value_objects import TaskStatus

Clock = Callable[[], datetime]

logger = logging.getLogger(__name__)


class ResumeTaskUseCase:
    """断点续传：失败任务在原始上传仍有效时重新入队。

    只重置状态，不重跑；实际执行由路由通过后台任务交给 `ExecuteConversionUseCase.execute_batch`
    （文档操作任务按 `TaskSnapshot.operation` 交给 `OperationTaskUseCase.execute`）。
    """

    def __init__(self, tasks: TaskRepository, storage: UploadStore, clock: Clock) -> None:
        self._tasks = tasks
        self._storage = storage
        self._clock = clock

    def execute(self, task_id: str) -> TaskSnapshot:
        for _ in range(CAS_MAX_RETRIES):
            task = self._tasks.get(task_id)
            if task is None:
                raise TaskNotFoundError(f"任务不存在: {task_id}")
            if task.status is not TaskStatus.FAILED:
                raise InvalidTaskStateError(
                    f"任务 {task_id} 当前状态为 {task.status.value}，无法续传"
                )
            if not all(self._storage.exists(document) for document in task.input_documents()):
                raise DomainError("原始上传文件已过期，无法续传，请重新提交")
            stale = ([task.result] if task.result is not None else []) + list(task.artifacts)
            expected = task.version
            task.requeue(self._clock())
            try:
                self._tasks.update(task, expected_version=expected)
                break
            except ConcurrentTaskUpdateError:
                continue
        else:
            raise ConcurrentTaskUpdateError(f"任务 {task_id} 连续并发冲突，续传未落库")
        for document in stale:
            try:
                self._storage.discard(document)
            except Exception as error:
                logger.warning(
                    "续传回收旧产物失败",
                    extra={
                        "code": "resume_cleanup_failed",
                        "error_type": type(error).__name__,
                    },
                )
        return TaskSnapshot.from_task(task)
