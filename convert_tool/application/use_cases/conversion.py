from __future__ import annotations

import logging
from datetime import datetime
from typing import Callable, Sequence

from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import StorageError, TaskNotFoundError
from convert_tool.domain.ports import ConversionRunner, FileStorage, TaskRepository
from convert_tool.domain.services import ConversionPolicy
from convert_tool.domain.value_objects import ConversionKey, Document, FileFormat, TaskStatus

from ..dto import SourceContent

logger = logging.getLogger(__name__)

Clock = Callable[[], datetime]
IdGenerator = Callable[[], str]


class CreateConversionBatchUseCase:
    def __init__(
        self,
        policy: ConversionPolicy,
        storage: FileStorage,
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

        documents = self._store_all(sources)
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

    def _store_all(self, sources: Sequence[SourceContent]) -> list[Document]:
        stored: list[Document] = []
        try:
            for item in sources:
                document = self._storage.store_upload(item.name, item.stream)
                if item.size and document.size != item.size:
                    raise StorageError(f"文件 {item.name} 落盘大小与上传大小不一致")
                stored.append(document)
            return stored
        except Exception:
            for document in stored:
                self._storage.discard(document)
            raise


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

        try:
            task.start(self._clock())
            self._tasks.update(task)
            task.advance(20, self._clock())
            self._tasks.update(task)
            result = self._runner.run(task)
            task.complete(result, self._clock())
            self._tasks.update(task)
        except Exception as error:
            self._mark_failed(task_id, error)

    def _mark_failed(self, task_id: str, error: Exception) -> None:
        stored = self._tasks.get(task_id)
        if stored is None or stored.status in (TaskStatus.COMPLETED, TaskStatus.FAILED):
            return
        stored.fail(f"{type(error).__name__}: {error}", self._clock())
        self._tasks.update(stored)


class RunBatchUseCase:
    def __init__(self, single: ExecuteConversionUseCase) -> None:
        self._single = single

    def execute(self, task_ids: Sequence[str]) -> None:
        for task_id in task_ids:
            try:
                self._single.execute(task_id)
            except Exception:
                logger.exception("批处理任务执行异常: %s", task_id)
