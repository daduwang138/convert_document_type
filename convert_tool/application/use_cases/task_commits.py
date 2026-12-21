"""任务状态提交的公共 CAS 原语：转换 / OCR 流水线 / 文档操作共用同一套重试语义。

并发冲突不是业务失败：重取最新态再重放；取消优先于一切推进；任务已被外部收敛到
终态时，调用方不得再用本地结果覆盖存储状态。
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from convert_tool.domain.entities import CAS_MAX_RETRIES, ConversionTask
from convert_tool.domain.exceptions import (
    ConcurrentTaskUpdateError,
    TaskCancelledError,
    TaskNotFoundError,
)
from convert_tool.domain.ports import TaskRepository
from convert_tool.domain.value_objects import TaskStatus

logger = logging.getLogger(__name__)


def commit(
    tasks: TaskRepository,
    task_id: str,
    action: Callable[[ConversionTask], None],
) -> None:
    """对存储中的最新任务态应用一次变更。

    任务已被取消或被外部收敛到终态时抛 `TaskCancelledError`，调用方应立即停止后续阶段。
    """
    for _ in range(CAS_MAX_RETRIES):
        current = tasks.get(task_id)
        if current is None:
            raise TaskNotFoundError(f"任务不存在: {task_id}")
        if current.cancel_requested or current.status in TaskStatus.terminal():
            raise TaskCancelledError(task_id)
        expected = current.version
        action(current)
        try:
            tasks.update(current, expected_version=expected)
            return
        except ConcurrentTaskUpdateError:
            continue  # 取消或其它操作推进了版本：重取最新态，按取消优先重新判定
    raise ConcurrentTaskUpdateError(f"任务 {task_id} 连续并发冲突，放弃提交")


def converge(
    tasks: TaskRepository,
    task_id: str,
    mutate: Callable[[ConversionTask], None],
) -> bool:
    """把任务收敛到终态（异常/取消路径）；连续冲突只记日志，不向外抛。

    返回 False 表示任务不存在、已是终态或连续冲突后放弃；无论哪种情况调用方
    都不得再用本地对象覆盖存储状态。
    """
    for _ in range(CAS_MAX_RETRIES):
        stored = tasks.get(task_id)
        if stored is None or stored.status in TaskStatus.terminal():
            return False
        expected = stored.version
        mutate(stored)
        try:
            tasks.update(stored, expected_version=expected)
            return True
        except ConcurrentTaskUpdateError:
            continue  # 后台任务推进了版本，重取最新态再收敛
    logger.warning("任务 %s 连续并发冲突，终态未落库", task_id)
    return False
