from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime

from .exceptions import DomainError, InvalidTaskStateError
from .value_objects import (
    ArtifactInfo,
    Document,
    FileFormat,
    ImageExportOptions,
    LayoutMode,
    OperationType,
    StageProgress,
    StageStatus,
    TaskKind,
    TaskStatus,
)

# 任务以版本号做 CAS 写入；并发冲突不是业务失败，重取最新态后最多重试这么多次。
# 转换、OCR 流水线、取消、续传、启动恢复各用例共用同一上限。
CAS_MAX_RETRIES = 3


@dataclass
class ConversionTask:
    id: str
    source: Document
    target_format: FileFormat
    created_at: datetime
    updated_at: datetime
    status: TaskStatus = TaskStatus.PENDING
    progress: int = 0
    result: Document | None = None
    error: str | None = None
    stages: tuple[StageProgress, ...] = ()
    artifacts: tuple[Document, ...] = ()
    current_stage: str | None = None
    cancel_requested: bool = False
    error_code: str | None = None
    version: int = 0
    # PDF → Word 的落版方式；None 表示沿用全局默认（环境变量/引擎选择）
    layout: LayoutMode | None = None
    # 图片导出/像素格式参数（仅图片 → 图片有效）；None 表示沿用转换器默认
    image_options: ImageExportOptions | None = None
    # 文档操作任务：操作类型与原始参数；None 表示普通格式转换任务
    operation: OperationType | None = None
    operation_params: dict[str, str] = field(default_factory=dict)
    # 多文件操作的完整输入（含 task.source，即 inputs[0]）；空表示仅 task.source
    inputs: tuple[Document, ...] = ()
    # 任务类型：普通转换 / 文档操作 / OCR 流水线（决定续传分派）
    kind: TaskKind = TaskKind.CONVERSION
    # 产物形态摘要（目前仅 PDF → Word 上报）；None 表示尚未完成或不适用
    artifact_info: ArtifactInfo | None = None

    @classmethod
    def create(
        cls,
        task_id: str,
        source: Document,
        target_format: FileFormat,
        now: datetime,
        layout: LayoutMode | None = None,
        image_options: ImageExportOptions | None = None,
        operation: OperationType | None = None,
        operation_params: dict[str, str] | None = None,
        inputs: Sequence[Document] = (),
        kind: TaskKind | None = None,
    ) -> ConversionTask:
        resolved_kind = kind or (
            TaskKind.OPERATION if operation is not None else TaskKind.CONVERSION
        )
        return cls(
            id=task_id,
            source=source,
            target_format=target_format,
            created_at=now,
            updated_at=now,
            layout=layout,
            image_options=image_options,
            operation=operation,
            operation_params=dict(operation_params or {}),
            inputs=tuple(inputs),
            kind=resolved_kind,
        )

    def input_documents(self) -> tuple[Document, ...]:
        """任务全部输入文档：多文件操作取 inputs，其余任务只有 source。"""
        return self.inputs or (self.source,)

    def start(self, now: datetime) -> None:
        self._ensure(TaskStatus.PENDING, "启动")
        self.status = TaskStatus.RUNNING
        self.progress = 5
        self._touch(now)

    def advance(self, percent: int, now: datetime) -> None:
        self._ensure(TaskStatus.RUNNING, "更新进度")
        self.progress = max(self.progress, min(99, int(percent)))
        self._touch(now)

    def complete(
        self,
        result: Document,
        now: datetime,
        artifact: ArtifactInfo | None = None,
    ) -> None:
        self._ensure(TaskStatus.RUNNING, "标记完成")
        self.status = TaskStatus.COMPLETED
        self.progress = 100
        self.result = result
        self.artifact_info = artifact
        self._touch(now)

    def _converge(
        self,
        *,
        reason: str,
        code: str,
        now: datetime,
        stage_reason: str | None = None,
        clear_result: bool = False,
        allow_completed: bool = False,
        terminal: TaskStatus = TaskStatus.FAILED,
        preserve_updated_at: bool = False,
    ) -> bool:
        """终态收敛的内部原语，仅供 fail / expire_result / interrupt 调用。"""
        if self.status in TaskStatus.terminal():
            if not (allow_completed and self.status is TaskStatus.COMPLETED):
                return False
        if stage_reason is not None:
            self.stages = tuple(
                replace(stage, status=StageStatus.FAILED, message=stage_reason)
                if stage.status in (StageStatus.PENDING, StageStatus.RUNNING)
                else stage
                for stage in self.stages
            )
            self.current_stage = None
        if clear_result:
            self.result = None
        self.status = terminal
        self.error = reason
        self.error_code = code
        self.cancel_requested = False
        self.version += 1
        if not preserve_updated_at:
            self.updated_at = now
        return True

    def fail(self, reason: str, now: datetime, code: str | None = None) -> None:
        if not self._converge(reason=reason, code=code or "task_failed", now=now):
            raise InvalidTaskStateError(f"任务 {self.id} 已处于终态，无法重复标记失败")

    def fail_with(self, error: Exception, now: datetime) -> None:
        code = error.code if isinstance(error, DomainError) else type(error).__name__
        self.fail(f"{type(error).__name__}: {error}", now, code=code)

    def expire_result(self, now: datetime) -> bool:
        if self.status is not TaskStatus.COMPLETED or self.result is None:
            return False
        return self._converge(
            reason="结果文件已过期，请重新转换",
            code="result_expired",
            now=now,
            clear_result=True,
            allow_completed=True,
            terminal=TaskStatus.EXPIRED,
            preserve_updated_at=True,
        )

    def set_stages(self, stages: Sequence[tuple[str, str]], now: datetime) -> None:
        self._ensure_active("设置阶段")
        self.stages = tuple(StageProgress(name=name, label=label) for name, label in stages)
        self.current_stage = None
        self._touch(now)

    def _update_stage(
        self, name: str, status: StageStatus, percent: int, message: str, now: datetime
    ) -> None:
        self._ensure_active("更新阶段")
        self.current_stage = name
        self.stages = tuple(
            replace(
                stage,
                status=status,
                progress=percent,
                message=message,
            )
            if stage.name == name
            else stage
            for stage in self.stages
        )
        self._touch(now)

    def begin_stage(self, name: str, now: datetime) -> None:
        self._update_stage(name, StageStatus.RUNNING, 0, "", now)

    def advance_stage(self, name: str, percent: int, now: datetime) -> None:
        self._update_stage(name, StageStatus.RUNNING, int(percent), "", now)

    def complete_stage(self, name: str, now: datetime, message: str | None = None) -> None:
        current = next((stage.message for stage in self.stages if stage.name == name), "")
        self._update_stage(
            name,
            StageStatus.COMPLETED,
            100,
            current if message is None else message,
            now,
        )

    def fail_stage(self, name: str, reason: str, now: datetime) -> None:
        self._update_stage(name, StageStatus.FAILED, 0, reason, now)

    def add_artifact(self, document: Document, now: datetime) -> None:
        self._ensure_active("追加产物")
        self.artifacts = (*self.artifacts, document)
        self._touch(now)

    def request_cancel(self, now: datetime) -> None:
        self._ensure_active("请求取消")
        self.cancel_requested = True
        self._touch(now)

    def requeue(self, now: datetime) -> None:
        """显式状态迁移：把失败任务重置为可重新执行的 PENDING 态。"""
        if self.status is not TaskStatus.FAILED:
            raise InvalidTaskStateError(f"任务 {self.id} 不处于失败态，无法续传")
        self.status = TaskStatus.PENDING
        self.progress = 0
        self.result = None
        self.artifact_info = None
        self.error = None
        self.error_code = None
        self.cancel_requested = False
        self.current_stage = None
        self.artifacts = ()
        self.stages = tuple(
            replace(stage, status=StageStatus.PENDING, progress=0, message="")
            for stage in self.stages
        )
        self._touch(now)

    def interrupt(
        self,
        reason: str,
        now: datetime,
        stage_reason: str = "服务重启导致阶段中断",
        code: str = "task_interrupted",
    ) -> None:
        self._converge(reason=reason, code=code, now=now, stage_reason=stage_reason)

    def _ensure_active(self, action: str) -> None:
        if self.status in TaskStatus.terminal():
            raise InvalidTaskStateError(f"任务 {self.id} 已处于终态，无法{action}")

    def _ensure(self, expected: TaskStatus, action: str) -> None:
        if self.status is not expected:
            raise InvalidTaskStateError(
                f"任务 {self.id} 当前状态为 {self.status.value}，无法{action}"
            )

    def _touch(self, now: datetime) -> None:
        self.updated_at = now
        self.version += 1
