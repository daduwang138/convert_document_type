from __future__ import annotations

from datetime import datetime
from typing import Callable, Sequence

from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import DomainError, TaskNotFoundError
from convert_tool.domain.ports import (
    DocumentAnalyzer,
    FileStorage,
    OcrEngine,
    SearchableDocumentWriter,
    TaskRepository,
)
from convert_tool.domain.value_objects import FileFormat, TaskStatus

from ..dto import SourceContent
from ..upload import store_uploads
from .cancellation import TaskCancelledError
from .ocr_kernel import OcrRecognitionKernel, OcrRequestPolicy

Clock = Callable[[], datetime]
IdGenerator = Callable[[], str]

STAGE_PLAN = (
    ("detect", "文本层检测"),
    ("recognize", "页面渲染与文字识别"),
    ("write", "结果写出"),
)


class OcrPipelineUseCase:
    def __init__(
        self,
        storage: FileStorage,
        tasks: TaskRepository,
        analyzer: DocumentAnalyzer,
        engine: OcrEngine,
        writer: SearchableDocumentWriter,
        clock: Clock,
        id_generator: IdGenerator,
        min_confidence: float = 0.6,
    ) -> None:
        self._storage = storage
        self._tasks = tasks
        self._engine = engine
        self._clock = clock
        self._id_generator = id_generator
        self._kernel = OcrRecognitionKernel(
            analyzer, engine, writer, min_confidence
        )

    def _bind_engine(self) -> OcrEngine:
        snapshot = getattr(self._engine, "snapshot", None)
        return snapshot() if snapshot is not None else self._engine

    def create(self, sources: Sequence[SourceContent], target: FileFormat) -> str:
        OcrRequestPolicy.validate(
            self._engine.status, sources, target, label="OCR 流水线"
        )
        documents = store_uploads(self._storage, sources)
        task = ConversionTask.create(
            task_id=self._id_generator(),
            source=documents[0],
            target_format=target,
            now=self._clock(),
        )
        task.set_stages(STAGE_PLAN, self._clock())
        self._tasks.add(task)
        return task.id

    def execute(self, task_id: str) -> None:
        task = self._tasks.get(task_id)
        if task is None:
            raise TaskNotFoundError(f"任务不存在: {task_id}")
        if task.status is not TaskStatus.PENDING:
            return

        document = task.source
        ref = self._storage.allocate_result(task.id, task.target_format)
        now = self._clock

        def commit(action: Callable[[ConversionTask], None]) -> None:
            current = self._tasks.get(task_id)
            if current is None:
                raise TaskNotFoundError(f"任务不存在: {task_id}")
            if current.cancel_requested or current.status in (
                TaskStatus.COMPLETED,
                TaskStatus.FAILED,
            ):
                raise TaskCancelledError(task_id)
            expected = current.version
            action(current)
            self._tasks.update(current, expected_version=expected)

        def on_start(name: str) -> None:
            commit(lambda current: current.begin_stage(name, now()))

        def on_complete(name: str, message: str) -> None:
            def action(current: ConversionTask) -> None:
                current.complete_stage(name, now(), message or None)
                if name == "detect":
                    current.advance(25, now())
                elif name == "recognize":
                    current.advance(70, now())

            commit(action)

        try:
            commit(lambda current: current.start(now()))
            self._kernel.run(
                document,
                ref,
                task.target_format,
                engine=self._bind_engine(),
                on_start=on_start,
                on_complete=on_complete,
            )
            result = self._storage.publish_result(
                task.id, f"ocr_result.{task.target_format.value}", task.target_format
            )

            def finish(current: ConversionTask) -> None:
                current.add_artifact(result, now())
                current.complete(result, now())

            commit(finish)
        except TaskCancelledError:
            stored = self._tasks.get(task_id)
            expected = stored.version if stored is not None else None
            published = stored is not None and stored.status is TaskStatus.COMPLETED
            if not published:
                self._storage.release_result(ref)
            if stored is not None and stored.status not in (
                TaskStatus.COMPLETED,
                TaskStatus.FAILED,
            ):
                stored.interrupt(
                    "任务已取消", now(), "用户取消，阶段中断", code="task_cancelled"
                )
                self._tasks.update(stored, expected_version=expected)
        except Exception as error:
            stored = self._tasks.get(task_id)
            expected = stored.version if stored is not None else None
            published = stored is not None and stored.status is TaskStatus.COMPLETED
            if not published:
                self._storage.release_result(ref)
            if stored is not None and stored.status not in (
                TaskStatus.COMPLETED,
                TaskStatus.FAILED,
            ):
                code = (
                    error.code
                    if isinstance(error, DomainError)
                    else type(error).__name__
                )
                stored.interrupt(
                    f"{type(error).__name__}: {error}",
                    now(),
                    "任务执行失败，阶段中断",
                    code=code,
                )
                self._tasks.update(stored, expected_version=expected)
        finally:
            self._storage.discard(document)
