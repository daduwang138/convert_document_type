from __future__ import annotations

import logging
from datetime import datetime
from typing import Callable, Sequence

from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import (
    ConcurrentTaskUpdateError,
    TaskCancelledError,
    TaskNotFoundError,
)
from convert_tool.domain.ports import (
    ConversionRunner,
    UploadStore,
    TaskRepository,
)
from convert_tool.domain.services import ConversionPolicy
from convert_tool.domain.value_objects import ConversionKey, Document, FileFormat, TaskStatus

from ..dto import SourceContent
from ..upload import store_uploads

logger = logging.getLogger(__name__)

Clock = Callable[[], datetime]
IdGenerator = Callable[[], str]


class CreateConversionBatchUseCase:
    def __init__(
        self,
        policy: ConversionPolicy,
        storage: UploadStore,
        tasks: TaskRepository,
        clock: Clock,
        id_generator: IdGenerator,
    ) -> None:
        self._policy = policy
        self._storage = storage
        self._tasks = tasks
        self._clock = clock
        self._id_generator = id_generator

    def execute(self, sources: Sequence[SourceContent], target: FileFormat) -> tuple[str, ...]:
        if not sources:
            raise ValueError("至少需要上传一个文件")

        keys = [ConversionKey(FileFormat.from_filename(item.name), target) for item in sources]
        for key in keys:
            self._policy.require(key)

        documents = store_uploads(self._storage, sources)
        task_ids: list[str] = []
        for key, document in zip(keys, documents):
            task = ConversionTask.create(
                task_id=self._id_generator(),
                source=document,
                target_format=key.target,
                now=self._clock(),
            )
            self._tasks.add(task)
            task_ids.append(task.id)
        return tuple(task_ids)


class ExecuteConversionUseCase:
    def __init__(
        self,
        tasks: TaskRepository,
        runner: ConversionRunner,
        clock: Clock,
    ) -> None:
        self._tasks = tasks
        self._runner = runner
        self._clock = clock

    def execute(self, task_id: str) -> None:
        task = self._tasks.get(task_id)
        if task is None:
            raise TaskNotFoundError(f"任务不存在: {task_id}")
        if task.status is not TaskStatus.PENDING:
            return
        if task.cancel_requested:
            self._mark_cancelled(task_id)
            return

        try:
            expected = task.version
            task.start(self._clock())
            expected = self._save(task, expected)
            if self._cancellation_requested(task_id):
                self._mark_cancelled(task_id)
                return
            task.advance(20, self._clock())
            expected = self._save(task, expected)
            result = self._runner.run(task)
            task.complete(result, self._clock())
            self._save(task, expected)
        except Exception as error:
            self._mark_failed(task_id, error)

    def _save(self, task: ConversionTask, expected: int) -> int:
        """CAS 冲突不是业务失败：重取最新态，取消优先，否则合并版本后重放。"""
        for _ in range(3):
            try:
                self._tasks.update(task, expected_version=expected)
                return task.version
            except ConcurrentTaskUpdateError:
                current = self._tasks.get(task.id)
                if current is None:
                    raise
                if current.cancel_requested:
                    raise TaskCancelledError(
                        f"任务 {task.id} 在执行期间被取消"
                    ) from None
                if current.status in (TaskStatus.COMPLETED, TaskStatus.FAILED):
                    return current.version
                task.version = current.version + 1
                expected = current.version
        raise ConcurrentTaskUpdateError(
            f"任务 {task.id} 连续并发冲突，放弃提交"
        )

    def _cancellation_requested(self, task_id: str) -> bool:
        stored = self._tasks.get(task_id)
        return stored is not None and stored.cancel_requested

    def _mark_cancelled(self, task_id: str) -> None:
        stored = self._tasks.get(task_id)
        if stored is None or stored.status in (TaskStatus.COMPLETED, TaskStatus.FAILED):
            return
        expected = stored.version
        stored.interrupt(
            "任务已取消", self._clock(), "用户取消，阶段中断", code="task_cancelled"
        )
        self._tasks.update(stored, expected_version=expected)

    def _mark_failed(self, task_id: str, error: Exception) -> None:
        if isinstance(error, TaskCancelledError):
            self._mark_cancelled(task_id)
            return
        stored = self._tasks.get(task_id)
        if stored is None or stored.status in (TaskStatus.COMPLETED, TaskStatus.FAILED):
            return
        expected = stored.version
        stored.fail_with(error, self._clock())
        self._tasks.update(stored, expected_version=expected)


class RunBatchUseCase:
    def __init__(self, single: ExecuteConversionUseCase) -> None:
        self._single = single

    def execute(self, task_ids: Sequence[str]) -> None:
        for task_id in task_ids:
            try:
                self._single.execute(task_id)
            except Exception:
                logger.exception("批处理任务执行异常: %s", task_id)
