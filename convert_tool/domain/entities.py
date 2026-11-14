from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from .exceptions import InvalidTaskStateError
from .value_objects import Document, FileFormat, TaskStatus


@dataclass
class ConversionTask:
    id: str
    source: Document
    target_format: FileFormat
    created_at: datetime
    updated_at: datetime
    status: TaskStatus = TaskStatus.PENDING
    progress: int = 0
    result: Optional[Document] = None
    error: Optional[str] = None

    @classmethod
    def create(
        cls,
        task_id: str,
        source: Document,
        target_format: FileFormat,
        now: datetime,
    ) -> ConversionTask:
        return cls(
            id=task_id,
            source=source,
            target_format=target_format,
            created_at=now,
            updated_at=now,
        )

    def start(self, now: datetime) -> None:
        self._ensure(TaskStatus.PENDING, "启动")
        self.status = TaskStatus.RUNNING
        self.progress = 5
        self._touch(now)

    def advance(self, percent: int, now: datetime) -> None:
        self._ensure(TaskStatus.RUNNING, "更新进度")
        self.progress = max(self.progress, min(99, int(percent)))
        self._touch(now)

    def complete(self, result: Document, now: datetime) -> None:
        self._ensure(TaskStatus.RUNNING, "标记完成")
        self.status = TaskStatus.COMPLETED
        self.progress = 100
        self.result = result
        self._touch(now)

    def fail(self, reason: str, now: datetime) -> None:
        if self.status in (TaskStatus.COMPLETED, TaskStatus.FAILED):
            raise InvalidTaskStateError(f"任务 {self.id} 已处于终态，无法重复标记失败")
        self.status = TaskStatus.FAILED
        self.error = reason
        self._touch(now)

    def _ensure(self, expected: TaskStatus, action: str) -> None:
        if self.status is not expected:
            raise InvalidTaskStateError(
                f"任务 {self.id} 当前状态为 {self.status.value}，无法{action}"
            )

    def _touch(self, now: datetime) -> None:
        self.updated_at = now
