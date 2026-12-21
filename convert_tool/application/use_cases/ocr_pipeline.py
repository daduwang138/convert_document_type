from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from datetime import datetime

from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import (
    DomainError,
    TaskCancelledError,
    TaskNotFoundError,
)
from convert_tool.domain.ports import (
    DocumentAnalyzer,
    FileStorage,
    OcrEngine,
    SearchableDocumentWriter,
    TaskRepository,
)
from convert_tool.domain.value_objects import BlobRef, Document, FileFormat, TaskKind, TaskStatus

from ..dto import SourceContent
from ..upload import UploadPolicy, store_uploads
from .ocr_kernel import OcrRecognitionKernel, OcrRequestPolicy, bind_engine
from .task_commits import commit, converge

logger = logging.getLogger(__name__)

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
        upload_policy: UploadPolicy | None = None,
    ) -> None:
        self._storage = storage
        self._tasks = tasks
        self._engine = engine
        self._clock = clock
        self._id_generator = id_generator
        self._upload_policy = upload_policy
        self._kernel = OcrRecognitionKernel(analyzer, engine, writer, min_confidence)

    def create(self, sources: Sequence[SourceContent], target: FileFormat) -> str:
        OcrRequestPolicy.validate(self._engine.status, sources, target, label="OCR 流水线")
        documents = store_uploads(self._storage, sources, self._upload_policy)
        task = ConversionTask.create(
            task_id=self._id_generator(),
            source=documents[0],
            target_format=target,
            now=self._clock(),
            kind=TaskKind.OCR_PIPELINE,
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

        try:
            self._commit(task_id, lambda current: current.start(now()))
            self._kernel.run(
                document,
                ref,
                task.target_format,
                engine=bind_engine(self._engine),
                on_start=lambda name: self._stage_started(task_id, name),
                on_complete=lambda name, message: self._stage_completed(task_id, name, message),
                on_page=lambda done, total: self._page_progress(task_id, done, total),
            )
            result = self._storage.publish_result(
                task.id, f"ocr_result.{task.target_format.value}", task.target_format
            )
            self._complete(task_id, result)
        except TaskCancelledError:
            self._converge(
                task_id,
                ref,
                lambda stored: stored.interrupt(
                    "任务已取消", now(), "用户取消，阶段中断", code="task_cancelled"
                ),
            )
        except Exception as error:
            code = error.code if isinstance(error, DomainError) else type(error).__name__
            message = f"{type(error).__name__}: {error}"
            self._converge(
                task_id,
                ref,
                lambda stored: stored.interrupt(
                    message, now(), "任务执行失败，阶段中断", code=code
                ),
            )
        finally:
            # 成功才回收源文件；失败/取消保留源 blob，允许续传重新执行。
            stored = self._tasks.get(task_id)
            if stored is not None and stored.status is TaskStatus.COMPLETED:
                self._storage.discard(document)

    def _stage_started(self, task_id: str, name: str) -> None:
        now = self._clock
        self._commit(task_id, lambda current: current.begin_stage(name, now()))

    def _stage_completed(self, task_id: str, name: str, message: str) -> None:
        now = self._clock

        def action(current: ConversionTask) -> None:
            current.complete_stage(name, now(), message or None)
            if name == "detect":
                current.advance(25, now())
            elif name == "recognize":
                current.advance(70, now())

        self._commit(task_id, action)

    def _page_progress(self, task_id: str, done: int, total: int) -> None:
        # 每识别完一页推进一次进度；`_commit` 会重取最新态，顺带完成取消探测。
        now = self._clock
        percent = min(100, done * 100 // total) if total else 100

        def action(current: ConversionTask) -> None:
            current.advance_stage("recognize", percent, now())
            current.advance(25 + percent * 45 // 100, now())

        try:
            self._commit(task_id, action)
        except TaskCancelledError:
            # 取消是控制流，必须抛回识别器停止后续页，不能被进度容错吞掉。
            raise
        except Exception:  # 进度写库失败不影响识别本身（与转换链路一致）
            logger.debug("OCR 进度上报失败 task_id=%s", task_id, exc_info=True)

    def _complete(self, task_id: str, result: Document) -> None:
        now = self._clock

        def finish(current: ConversionTask) -> None:
            current.add_artifact(result, now())
            current.complete(result, now())

        self._commit(task_id, finish)

    def _commit(self, task_id: str, action: Callable[[ConversionTask], None]) -> None:
        """对存储中的最新任务态应用一次阶段变更；CAS 冲突重试、取消优先（见 task_commits）。"""
        commit(self._tasks, task_id, action)

    def _converge(
        self,
        task_id: str,
        ref: BlobRef,
        mutate: Callable[[ConversionTask], None],
    ) -> None:
        """把任务收敛到终态并回收未被采纳的结果；反复冲突时只记录日志，不向外抛。"""
        converge(self._tasks, task_id, mutate)
        stored = self._tasks.get(task_id)
        # 结果已被采纳为任务结果（COMPLETED）时不能回收；其余情况一律回收。
        if stored is None or stored.status is not TaskStatus.COMPLETED:
            self._storage.release_result(ref)
