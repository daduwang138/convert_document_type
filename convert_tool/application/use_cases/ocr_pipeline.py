from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from datetime import datetime

from convert_tool.domain.entities import CAS_MAX_RETRIES, ConversionTask
from convert_tool.domain.exceptions import (
    ConcurrentTaskUpdateError,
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
from convert_tool.domain.value_objects import BlobRef, FileFormat, TaskStatus

from ..dto import SourceContent
from ..upload import UploadPolicy, store_uploads
from .ocr_kernel import OcrRecognitionKernel, OcrRequestPolicy, bind_engine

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

        def on_start(name: str) -> None:
            self._commit(task_id, lambda current: current.begin_stage(name, now()))

        def on_complete(name: str, message: str) -> None:
            def action(current: ConversionTask) -> None:
                current.complete_stage(name, now(), message or None)
                if name == "detect":
                    current.advance(25, now())
                elif name == "recognize":
                    current.advance(70, now())

            self._commit(task_id, action)

        def on_page(done: int, total: int) -> None:
            # 每识别完一页推进一次进度；`_commit` 会重取最新态，顺带完成取消探测。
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

        try:
            self._commit(task_id, lambda current: current.start(now()))
            self._kernel.run(
                document,
                ref,
                task.target_format,
                engine=bind_engine(self._engine),
                on_start=on_start,
                on_complete=on_complete,
                on_page=on_page,
            )
            result = self._storage.publish_result(
                task.id, f"ocr_result.{task.target_format.value}", task.target_format
            )

            def finish(current: ConversionTask) -> None:
                current.add_artifact(result, now())
                current.complete(result, now())

            self._commit(task_id, finish)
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
            self._storage.discard(document)

    def _commit(self, task_id: str, action: Callable[[ConversionTask], None]) -> None:
        """对存储中的最新任务态应用一次阶段变更；CAS 冲突时重取重试，取消优先。

        与转换链路（`ExecuteConversionUseCase._save`）遵循同一约定：冲突不是业务失败。
        任务已被取消或被外部收敛到终态时抛 `TaskCancelledError`，调用方应立即停止后续阶段。
        """
        for _ in range(CAS_MAX_RETRIES):
            current = self._tasks.get(task_id)
            if current is None:
                raise TaskNotFoundError(f"任务不存在: {task_id}")
            if current.cancel_requested or current.status in TaskStatus.terminal():
                raise TaskCancelledError(task_id)
            expected = current.version
            action(current)
            try:
                self._tasks.update(current, expected_version=expected)
                return
            except ConcurrentTaskUpdateError:
                continue  # 取消或其它操作推进了版本：重取最新态，按取消优先重新判定
        raise ConcurrentTaskUpdateError(f"任务 {task_id} 连续并发冲突，放弃提交")

    def _converge(
        self,
        task_id: str,
        ref: BlobRef,
        mutate: Callable[[ConversionTask], None],
    ) -> None:
        """把任务收敛到终态并回收未被采纳的结果；反复冲突时只记录日志，不向外抛。

        这里运行在异常处理路径上：再抛异常只会打断后台任务，让任务停在 RUNNING。
        """
        published = False
        for _ in range(CAS_MAX_RETRIES):
            stored = self._tasks.get(task_id)
            if stored is None:
                break
            if stored.status is TaskStatus.COMPLETED:
                published = True  # 结果已被采纳为任务结果，不能回收
                break
            if stored.status in TaskStatus.terminal():
                break
            expected = stored.version
            mutate(stored)
            try:
                self._tasks.update(stored, expected_version=expected)
                break
            except ConcurrentTaskUpdateError:
                continue  # 其它操作推进了版本：重取最新态再收敛
        else:
            logger.warning("任务 %s 连续并发冲突，终态未落库", task_id)
        if not published:
            self._storage.release_result(ref)
