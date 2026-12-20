from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from convert_tool.application.dto import TaskSnapshot
from convert_tool.domain.entities import CAS_MAX_RETRIES
from convert_tool.domain.exceptions import (
    ConcurrentTaskUpdateError,
    TaskCancelledError,
    TaskNotFoundError,
)
from convert_tool.domain.ports import TaskRepository
from convert_tool.domain.value_objects import TaskStatus

Clock = Callable[[], datetime]

__all__ = ["CancelTaskUseCase", "CancellationProbe", "TaskCancelledError"]


class CancellationProbe:
    """供长任务内部页级循环读取最新取消标记。"""

    def __init__(self, tasks: TaskRepository) -> None:
        self._tasks = tasks

    def __call__(self, task_id: str) -> bool:
        task = self._tasks.get(task_id)
        return task is not None and task.cancel_requested


class CancelTaskUseCase:
    def __init__(self, tasks: TaskRepository, clock: Clock) -> None:
        self._tasks = tasks
        self._clock = clock

    def execute(self, task_id: str) -> TaskSnapshot:
        for _ in range(CAS_MAX_RETRIES):
            task = self._tasks.get(task_id)
            if task is None:
                raise TaskNotFoundError(f"任务不存在: {task_id}")
            if task.status in TaskStatus.terminal() or task.cancel_requested:
                return TaskSnapshot.from_task(task)
            expected = task.version
            task.request_cancel(self._clock())
            try:
                self._tasks.update(task, expected_version=expected)
                return TaskSnapshot.from_task(task)
            except ConcurrentTaskUpdateError:
                continue  # 后台任务推进了版本，重取最新态再标记
        raise ConcurrentTaskUpdateError(f"任务 {task_id} 连续并发冲突，取消未落库")
