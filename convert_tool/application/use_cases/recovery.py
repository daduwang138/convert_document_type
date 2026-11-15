from __future__ import annotations

import logging
from datetime import datetime
from typing import Callable

from convert_tool.domain.exceptions import ConcurrentTaskUpdateError
from convert_tool.domain.ports import TaskRepository
from convert_tool.domain.value_objects import TaskStatus

logger = logging.getLogger(__name__)

INTERRUPTION_MESSAGE = "服务重启导致任务中断，原始文件仍有效时可点击「继续」重新执行"


class RecoverInterruptedTasksUseCase:
    def __init__(
        self, tasks: TaskRepository, clock: Callable[[], datetime]
    ) -> None:
        self._tasks = tasks
        self._clock = clock

    def execute(self) -> int:
        recovered = 0
        for task in self._tasks.list_all():
            if task.status not in (TaskStatus.PENDING, TaskStatus.RUNNING):
                continue
            expected = task.version
            task.interrupt(INTERRUPTION_MESSAGE, self._clock())
            try:
                self._tasks.update(task, expected_version=expected)
            except ConcurrentTaskUpdateError:
                logger.info("任务 %s 在恢复期间被并发更新，跳过", task.id)
                continue
            recovered += 1
        if recovered:
            logger.info("启动恢复：将 %s 个中断任务标记为失败", recovered)
        return recovered
