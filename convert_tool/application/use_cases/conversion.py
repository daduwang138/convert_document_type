from __future__ import annotations

from datetime import datetime
from typing import Callable, Sequence

from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import TaskNotFoundError
from convert_tool.domain.ports import ConversionRunner, FileStorage, TaskRepository
from convert_tool.domain.services import ConversionPolicy
from convert_tool.domain.value_objects import ConversionKey, FileFormat, TaskStatus

from ..dto import SourceContent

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

        task_ids: list[str] = []
        for source, key in zip(sources, keys):
            document = self._storage.store_upload(source.name, source.stream)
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

        try:
            task.start(self._clock())
            self._tasks.update(task)
            task.advance(20, self._clock())
            self._tasks.update(task)
            result = self._runner.run(task)
            task.complete(result, self._clock())
            self._tasks.update(task)
        except Exception as error:
            task.fail(f"{type(error).__name__}: {error}", self._clock())
            self._tasks.update(task)


class RunBatchUseCase:
    def __init__(self, single: ExecuteConversionUseCase) -> None:
        self._single = single

    def execute(self, task_ids: Sequence[str]) -> None:
        for task_id in task_ids:
            self._single.execute(task_id)
