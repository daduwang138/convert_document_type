from __future__ import annotations

from datetime import datetime
from typing import Callable, Sequence

from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import (
    ConversionError,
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

        source_path = self._storage.path_of(task.source)
        result_path = self._storage.allocate_result(task.id, task.target_format)
        try:
            task.start(self._clock())
            self._tasks.update(task)

            task.begin_stage("detect", self._clock())
            self._tasks.update(task)
            analysis = self._analyzer.analyze(source_path)
            if analysis.page_count == 0:
                raise ConversionError("PDF 中没有可处理的页面")
            task.complete_stage("detect", self._clock())
            task.advance(25, self._clock())
            self._tasks.update(task)

            task.begin_stage("recognize", self._clock())
            self._tasks.update(task)
            pages = self._engine.recognize(source_path)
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
            task.complete_stage("recognize", self._clock(), review_note)
            task.advance(70, self._clock())
            self._tasks.update(task)

            task.begin_stage("write", self._clock())
            self._tasks.update(task)
            self._writer.write(source_path, pages, result_path, task.target_format)
            result = self._storage.publish_result(
                task.id, f"ocr_result.{task.target_format.value}", task.target_format
            )
            task.add_artifact(result, self._clock())
            task.complete_stage("write", self._clock())
            task.complete(result, self._clock())
            self._tasks.update(task)
        except Exception as error:
            self._storage.release_result(result_path)
            stored = self._tasks.get(task_id)
            if stored is not None and stored.status not in (
                TaskStatus.COMPLETED,
                TaskStatus.FAILED,
            ):
                stored.fail(f"{type(error).__name__}: {error}", self._clock())
                self._tasks.update(stored)
