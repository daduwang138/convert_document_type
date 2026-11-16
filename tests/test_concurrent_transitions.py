from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

from convert_tool.application.use_cases.cancellation import CancelTaskUseCase
from convert_tool.application.use_cases.resume import ResumeTaskUseCase
from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import ConcurrentTaskUpdateError
from convert_tool.domain.value_objects import Document, FileFormat, TaskStatus
from tests.fixtures.in_memory_task_repository import InMemoryTaskRepository

NOW = datetime(2026, 1, 1, tzinfo=UTC)


class FlakyRepo(InMemoryTaskRepository):
    """第一次 update 模拟后台任务抢先推进版本。"""

    def __init__(self, task: ConversionTask) -> None:
        super().__init__()
        self.add(task)
        self.conflicts = 1

    def update(self, task, expected_version=None):
        if self.conflicts:
            self.conflicts -= 1
            current = self.get(task.id)
            current.version += 1
            super().update(current)
            raise ConcurrentTaskUpdateError("conflict")
        return super().update(task, expected_version=expected_version)


def _failed_task() -> ConversionTask:
    task = ConversionTask.create(
        "t1", Document("f" * 32, "a.pdf", FileFormat("pdf"), 10), FileFormat("txt"), NOW
    )
    task.start(NOW)
    task.fail("boom", NOW)
    return task


def test_cancel_retries_on_cas_conflict():
    repo = FlakyRepo(_failed_task())
    # 让任务处于非终态以便取消
    task = repo.get("t1")
    task.status = TaskStatus.RUNNING
    repo.add(task)
    snapshot = CancelTaskUseCase(repo, lambda: NOW).execute("t1")
    assert snapshot.cancel_requested is True


def test_resume_retries_on_cas_conflict():
    repo = FlakyRepo(_failed_task())
    storage = SimpleNamespace(exists=lambda document: True, discard=lambda document: None)
    snapshot = ResumeTaskUseCase(repo, storage, lambda: NOW).execute("t1")
    assert snapshot.status == "pending"
