from __future__ import annotations

from datetime import datetime
from typing import Callable, Sequence

from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import (
    ConversionError,
    DomainError,
    InvalidOperationInputError,
    OcrUnavailableError,
    TaskNotFoundError,
)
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
        self._analyzer = analyzer
        self._engine = engine
        self._writer = writer
        self._clock = clock
        self._id_generator = id_generator
        self._min_confidence = min_confidence

    def create(self, sources: Sequence[SourceContent], target: FileFormat) -> str:
        status = self._engine.status
        if not status.available:
            raise OcrUnavailableError(status.reason)
        if len(sources) != 1:
            raise InvalidOperationInputError("OCR 流水线一次只处理一个 PDF 文件")
        if FileFormat.from_filename(sources[0].name).value != "pdf":
            raise InvalidOperationInputError("OCR 流水线目前只接受 PDF 文件")
        if target.value not in ("pdf", "txt"):
            raise InvalidOperationInputError("OCR 只支持输出 pdf / txt")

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
            action(current)
            self._tasks.update(current)

        try:
            commit(lambda current: current.start(now()))
            commit(lambda current: current.begin_stage("detect", now()))
            analysis = self._analyzer.analyze(document)
            if analysis.page_count == 0:
                raise ConversionError("PDF 中没有可处理的页面")

            def finish_detect(current: ConversionTask) -> None:
                current.complete_stage("detect", now())
                current.advance(25, now())

            commit(finish_detect)
            commit(lambda current: current.begin_stage("recognize", now()))
            pages = self._engine.recognize(document)
            low_confidence = sum(
                1
                for page in pages
                for line in page.boxes
                if line.confidence < self._min_confidence
            )
            review_note = (
                f"{low_confidence} 行低于置信度阈值 "
                f"{self._min_confidence:.2f}，建议人工校对"
                if low_confidence
                else ""
            )

            def finish_recognize(current: ConversionTask) -> None:
                current.complete_stage("recognize", now(), review_note)
                current.advance(70, now())

            commit(finish_recognize)
            commit(lambda current: current.begin_stage("write", now()))
            self._writer.write(document, pages, ref, task.target_format)
            result = self._storage.publish_result(
                task.id, f"ocr_result.{task.target_format.value}", task.target_format
            )

            def finish(current: ConversionTask) -> None:
                current.add_artifact(result, now())
                current.complete_stage("write", now())
                current.complete(result, now())

            commit(finish)
        except Exception as error:
            stored = self._tasks.get(task_id)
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
                self._tasks.update(stored)
        finally:
            self._storage.discard(document)
