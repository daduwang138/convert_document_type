from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime

from convert_tool.domain.compat import accepts_keyword
from convert_tool.domain.entities import CAS_MAX_RETRIES, ConversionTask
from convert_tool.domain.exceptions import (
    ConcurrentTaskUpdateError,
    TaskCancelledError,
    TaskNotFoundError,
)
from convert_tool.domain.ports import (
    ConversionRunner,
    TaskRepository,
    UploadStore,
)
from convert_tool.domain.services import ConversionPolicy
from convert_tool.domain.value_objects import (
    ArtifactInfo,
    ConversionKey,
    Document,
    FileFormat,
    ImageExportOptions,
    LayoutMode,
    TaskStatus,
)

from ..dto import SourceContent
from ..upload import UploadPolicy, store_uploads
from .task_commits import converge

logger = logging.getLogger(__name__)

Clock = Callable[[], datetime]
IdGenerator = Callable[[], str]


@dataclass
class _ProgressState:
    """转换期间进度上报的游标：expected 为 None 表示任务已被外部收敛，停止上报。"""

    expected: int | None
    last: int = 0


class CreateConversionBatchUseCase:
    def __init__(
        self,
        policy: ConversionPolicy,
        storage: UploadStore,
        tasks: TaskRepository,
        clock: Clock,
        id_generator: IdGenerator,
        upload_policy: UploadPolicy | None = None,
    ) -> None:
        self._policy = policy
        self._storage = storage
        self._tasks = tasks
        self._clock = clock
        self._id_generator = id_generator
        # 配置级上传限额：HTTP 入口把 settings 的限额透传进来，
        # 否则 store_uploads 的兜底默认值（200 MB）会把调大后的限额又压回去。
        self._upload_policy = upload_policy

    def execute(
        self,
        sources: Sequence[SourceContent],
        target: FileFormat,
        layout: LayoutMode | None = None,
        image_options: ImageExportOptions | None = None,
    ) -> tuple[str, ...]:
        if not sources:
            raise ValueError("至少需要上传一个文件")

        keys = [ConversionKey(FileFormat.from_filename(item.name), target) for item in sources]
        for key in keys:
            self._policy.require(key)

        documents = store_uploads(self._storage, sources, self._upload_policy)
        task_ids: list[str] = []
        for key, document in zip(keys, documents, strict=True):
            task = ConversionTask.create(
                task_id=self._id_generator(),
                source=document,
                target_format=key.target,
                now=self._clock(),
                layout=layout,
                image_options=image_options,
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
        *,
        run_task: Callable[[Callable[[], None]], None] | None = None,
        batch_workers: int = 1,
    ) -> None:
        self._tasks = tasks
        self._runner = runner
        self._clock = clock
        # 执行单个任务的方式；由容器注入闸门执行器，未注入时直接执行。
        self._run_task = run_task
        self._batch_workers = max(1, batch_workers)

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
            saved = self._save(task, expected)
            if saved is None:
                return
            expected = saved
            if self._cancellation_requested(task_id):
                self._mark_cancelled(task_id)
                return
            task.advance(20, self._clock())
            saved = self._save(task, expected)
            if saved is None:
                return
            expected = saved
            # 转换期间上报真实进度：转换器给出 0–100 的完成度，这里映射到
            # 20–95 的任务进度区间，并按百分比变化节流写库（大文件页数多，
            # 每页一次写库会拖慢转换）。
            progress = _ProgressState(expected=expected)
            result, artifact = self._run_with_progress(task, self._progress_sink(task, progress))
            expected = progress.expected if progress.expected is not None else expected
            task.complete(result, self._clock(), artifact=artifact)
            self._save(task, expected)
        except Exception as error:
            self._mark_failed(task_id, error)

    def execute_batch(self, task_ids: Sequence[str]) -> None:
        """执行一批任务；单个任务失败只记录日志，不中断其余任务。

        并行度大于 1 时用线程池同时推进多个任务，每个任务各自经 ``run_task``
        申请闸门：闸门按任务计数，而不是整批独占一个槽位串行跑完。
        """
        if not task_ids:
            return
        workers = max(1, min(self._batch_workers, len(task_ids)))
        if workers == 1:
            for task_id in task_ids:
                self._execute_one(task_id)
            return
        self._execute_parallel(task_ids, workers)

    def _execute_parallel(self, task_ids: Sequence[str], workers: int) -> None:
        """用守护线程并行执行批次：关闭超时后不阻塞解释器退出（下次启动按中断恢复）。"""
        pending: queue.Queue[str] = queue.Queue()
        for task_id in task_ids:
            pending.put(task_id)
        errors: list[BaseException] = []
        lock = threading.Lock()

        def worker() -> None:
            while True:
                try:
                    task_id = pending.get_nowait()
                except queue.Empty:
                    return
                try:
                    self._execute_one(task_id)
                except BaseException as error:  # pragma: no cover - BaseException 兜底
                    with lock:
                        errors.append(error)
                    return

        threads = [
            threading.Thread(target=worker, name=f"convert-batch-{index}", daemon=True)
            for index in range(workers)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        if errors:
            raise errors[0]

    def _execute_one(self, task_id: str) -> None:
        try:
            if self._run_task is not None:
                self._run_task(lambda: self.execute(task_id))
            else:
                self.execute(task_id)
        except Exception:
            logger.exception("批处理任务执行异常: %s", task_id)

    def _run_with_progress(
        self, task: ConversionTask, on_progress: Callable[[int], None]
    ) -> tuple[Document, ArtifactInfo | None]:
        """调用执行器并收集产物形态；未实现回调的旧执行器退化为普通调用。

        进度与产物摘要都是展示信息，不应成为执行器实现的硬性要求；产物摘要取
        最后一次上报值，在任务完成时一次性随结果写入任务记录。
        """
        run = self._runner.run
        reported: list[ArtifactInfo] = []
        kwargs: dict[str, Callable[..., None]] = {}
        if accepts_keyword(run, "on_progress"):
            kwargs["on_progress"] = on_progress
        if accepts_keyword(run, "on_artifact"):
            kwargs["on_artifact"] = reported.append
        result = run(task, **kwargs) if kwargs else run(task)
        return result, reported[-1] if reported else None

    def _progress_sink(self, task: ConversionTask, state: _ProgressState) -> Callable[[int], None]:
        """构造进度回调：把转换器的完成度写进任务（节流 + CAS 冲突重取）。

        转换器给出 0–100 的完成度，映射到任务进度 20–95（5% 为启动、100% 为完成）。
        写入失败不打断转换：进度只是展示信息，不能让长任务因此失败。
        """

        def sink(percent: int) -> None:
            if state.last and percent - state.last < 2 and percent < 95:
                return  # 变化不足 2% 不写库
            task.advance(20 + int(percent * 0.75), self._clock())
            expected = state.expected
            if expected is None:
                return
            try:
                saved = self._save(task, int(expected))
            except TaskCancelledError:
                # 取消是控制流，不能被「进度写库失败不影响转换」吞掉；
                # 抛回转换器页级循环，立即停止后续页并回收中间产物。
                raise
            except Exception:  # 进度写库失败不影响转换本身
                logger.debug("进度上报失败 task_id=%s", task.id, exc_info=True)
                return
            if saved is None:
                state.expected = None  # 任务已被外部收敛，停止上报
                return
            state.expected = saved
            state.last = percent

        return sink

    def _save(self, task: ConversionTask, expected: int) -> int | None:
        """CAS 冲突不是业务失败：重取最新态，取消优先，否则合并版本后重放。

        返回 None 表示任务已被外部收敛到终态（如启动恢复），本地执行结果不得
        再覆盖存储状态，调用方应立即停止。
        """
        for _ in range(CAS_MAX_RETRIES):
            try:
                self._tasks.update(task, expected_version=expected)
                return task.version
            except ConcurrentTaskUpdateError:
                current = self._tasks.get(task.id)
                if current is None:
                    raise
                if current.cancel_requested:
                    raise TaskCancelledError(f"任务 {task.id} 在执行期间被取消") from None
                if current.status in TaskStatus.terminal():
                    return None
                task.version = current.version + 1
                expected = current.version
        raise ConcurrentTaskUpdateError(f"任务 {task.id} 连续并发冲突，放弃提交")

    def _cancellation_requested(self, task_id: str) -> bool:
        stored = self._tasks.get(task_id)
        return stored is not None and stored.cancel_requested

    def _apply_to_stored(self, task_id: str, mutate: Callable[[ConversionTask], None]) -> bool:
        """对存储中的最新任务态应用一次终态收敛；CAS 语义见 `task_commits.converge`。"""
        return converge(self._tasks, task_id, mutate)

    def _mark_cancelled(self, task_id: str) -> None:
        self._apply_to_stored(
            task_id,
            lambda stored: stored.interrupt(
                "任务已取消", self._clock(), "用户取消，阶段中断", code="task_cancelled"
            ),
        )

    def _mark_failed(self, task_id: str, error: Exception) -> None:
        if isinstance(error, TaskCancelledError):
            self._mark_cancelled(task_id)
            return
        try:
            self._apply_to_stored(task_id, lambda stored: stored.fail_with(error, self._clock()))
        except Exception:
            # 这里运行在异常处理路径上，再抛出只会掩盖原始错误。
            logger.exception("标记任务失败时出错 task_id=%s", task_id)
