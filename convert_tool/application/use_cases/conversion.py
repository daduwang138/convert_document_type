from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime

from convert_tool.domain.entities import ConversionTask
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
    ConversionKey,
    Document,
    FileFormat,
    ImageExportOptions,
    LayoutMode,
    TaskStatus,
)

from ..dto import SourceContent
from ..upload import UploadPolicy, store_uploads

logger = logging.getLogger(__name__)

# CAS 冲突重试上限：超过即放弃提交，交由调用方按失败处理。
CAS_MAX_RETRIES = 3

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
        # 否则 store_uploads 的兜底默认值（100 MB）会把调大后的限额又压回去。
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

        documents = store_uploads(self._storage, sources, self._upload_policy or UploadPolicy())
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
            result = self._run_with_progress(task, self._progress_sink(task, progress))
            expected = progress.expected if progress.expected is not None else expected
            task.complete(result, self._clock())
            self._save(task, expected)
        except Exception as error:
            self._mark_failed(task_id, error)

    def execute_batch(self, task_ids: Sequence[str]) -> None:
        """顺序执行一批任务；单个任务失败只记录日志，不中断其余任务。"""
        for task_id in task_ids:
            try:
                self.execute(task_id)
            except Exception:
                logger.exception("批处理任务执行异常: %s", task_id)

    def _run_with_progress(
        self, task: ConversionTask, on_progress: Callable[[int], None]
    ) -> Document:
        """调用执行器；执行器未实现进度回调时退化为普通调用。

        进度是展示信息，不应成为执行器实现的硬性要求（旧实现/自定义实现仍可用）。
        """
        from convert_tool.domain.compat import accepts_keyword

        run = self._runner.run
        if accepts_keyword(run, "on_progress"):
            return run(task, on_progress=on_progress)
        return run(task)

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
        """对存储中的最新任务态应用一次终态收敛，CAS 冲突时重取重试。

        返回 False 表示任务不存在、已是终态或连续冲突后放弃；无论哪种情况
        调用方都不得再用本地对象覆盖存储状态。
        """
        for _ in range(CAS_MAX_RETRIES):
            stored = self._tasks.get(task_id)
            if stored is None or stored.status in TaskStatus.terminal():
                return False
            expected = stored.version
            mutate(stored)
            try:
                self._tasks.update(stored, expected_version=expected)
                return True
            except ConcurrentTaskUpdateError:
                continue  # 后台任务推进了版本，重取最新态再收敛
        logger.warning("任务 %s 连续并发冲突，终态未落库", task_id)
        return False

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
