from __future__ import annotations

from datetime import datetime
from typing import Callable

from convert_tool.application.dto import TaskSnapshot
from convert_tool.domain.exceptions import TaskNotFoundError
from convert_tool.domain.ports import TaskRepository
from convert_tool.domain.value_objects import TaskStatus

Clock = Callable[[], datetime]


class TaskCancelledError(Exception):
    """协作式取消信号：后台用例在提交下一阶段前检查到取消时抛出。"""


class CancelTaskUseCase:
    def __init__(self, tasks: TaskRepository, clock: Clock) -> None:
        self._tasks = tasks
        self._clock = clock

    def execute(self, task_id: str) -> TaskSnapshot:
        task = self._tasks.get(task_id)
        if task is None:
            raise TaskNotFoundError(f"任务不存在: {task_id}")
        terminal = task.status in (TaskStatus.COMPLETED, TaskStatus.FAILED)
        if not terminal and not task.cancel_requested:
            expected = task.version
            task.request_cancel(self._clock())
            self._tasks.update(task, expected_version=expected)
        return TaskSnapshot.from_task(task)
