"""MFQ · FI：功能交互用例（设计节点见 docs/TEST_DESIGN.md §3）。"""

from __future__ import annotations

import zipfile
from datetime import timedelta

from convert_tool.application.use_cases.conversion import ExecuteConversionUseCase
from convert_tool.application.use_cases.expiration import PurgeExpiredResultsUseCase
from convert_tool.application.use_cases.queries import BuildResultArchiveUseCase
from convert_tool.application.use_cases.recovery import RecoverInterruptedTasksUseCase
from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.value_objects import (
    ConversionKey,
    Document,
    FileFormat,
    Quality,
    TaskStatus,
)
from convert_tool.infrastructure.archiving import ZipArchiveWriter
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.engine import LocalConversionRunner
from convert_tool.infrastructure.converters.registry import (
    ConversionRegistration,
    ConverterRegistry,
)
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from convert_tool.interfaces.http.container import Container
from tests.conftest import NOW, settings_for
from tests.fixtures.in_memory_task_repository import InMemoryTaskRepository

KEY = ConversionKey(FileFormat("txt"), FileFormat("pdf"))


def pending(task_id: str) -> ConversionTask:
    return ConversionTask.create(
        task_id,
        Document(f"src-{task_id}", "a.txt", FileFormat("txt"), 1),
        FileFormat("pdf"),
        NOW,
    )


class EmptyResultConverter:
    """模拟转换器异常：正常返回但目标文件为空。"""

    def convert(self, context: ConversionContext) -> None:
        context.target_path.write_bytes(b"")


def test_fi01_empty_result_is_removed_and_task_failed(tmp_path):
    storage = LocalFileStorage(tmp_path)
    tasks = InMemoryTaskRepository()
    task = pending("t1")
    tasks.add(task)
    registry = ConverterRegistry(
        [
            ConversionRegistration(
                key=KEY,
                converter=EmptyResultConverter(),
                quality=Quality.HIGH,
                label="空结果",
            )
        ]
    )
    runner = LocalConversionRunner(storage, registry)

    ExecuteConversionUseCase(tasks, runner, lambda: NOW).execute("t1")

    loaded = tasks.get("t1")
    assert loaded.status is TaskStatus.FAILED
    assert not (storage._blobs / "t1.pdf").exists()


def completed(task_id: str, name: str = "out.pdf") -> ConversionTask:
    task = pending(task_id)
    task.start(NOW)
    task.complete(Document(task_id, name, FileFormat("pdf"), 5), NOW)
    return task


def test_fi02_archive_dedupes_duplicate_result_names(tmp_path):
    storage = LocalFileStorage(tmp_path)
    tasks = InMemoryTaskRepository()
    for task_id in ("t1", "t2"):
        document = Document(task_id, "out.pdf", FileFormat("pdf"), 4)
        (storage._blobs / f"{task_id}.pdf").write_bytes(b"pdf-" + task_id.encode())
        task = pending(task_id)
        task.start(NOW)
        task.complete(document, NOW)
        tasks.add(task)

    stream, filename = BuildResultArchiveUseCase(
        tasks, ZipArchiveWriter(storage, storage.path_of)
    ).execute(["t1", "t2"])

    assert filename == "converted_files.zip"
    with zipfile.ZipFile(stream) as archive:
        assert archive.namelist() == ["out.pdf", "out(1).pdf"]


def test_fi03_recovery_does_not_revive_terminal_tasks(tmp_path):
    tasks = InMemoryTaskRepository()
    running = pending("running")
    running.start(NOW)
    completed_task = completed("done")
    tasks.add(running)
    tasks.add(completed_task)

    count = RecoverInterruptedTasksUseCase(tasks, lambda: NOW).execute()

    assert count == 1
    assert tasks.get("running").status is TaskStatus.FAILED
    assert tasks.get("running").error_code == "task_interrupted"
    assert tasks.get("done").status is TaskStatus.COMPLETED
    assert tasks.get("done").error_code is None


def test_fi03_recovery_clears_stale_cancel_marker(tmp_path):
    tasks = InMemoryTaskRepository()
    task = pending("cancelled")
    task.start(NOW)
    task.request_cancel(NOW)
    tasks.add(task)

    RecoverInterruptedTasksUseCase(tasks, lambda: NOW).execute()

    loaded = tasks.get("cancelled")
    assert loaded.status is TaskStatus.FAILED
    assert loaded.cancel_requested is False


def test_fi04_protected_blobs_cover_nonterminal_tasks(tmp_path):
    container = Container(settings_for(tmp_path))
    try:
        task = pending("active")
        task.start(NOW)
        task.add_artifact(Document("artifact-1", "a.txt", FileFormat("txt"), 1), NOW)
        container._tasks.add(task)

        protected = container._protected_blob_ids()

        assert {"src-active", "artifact-1"} <= protected
    finally:
        container.close()


def test_fi04_purge_skips_tasks_updated_after_snapshot(tmp_path):
    storage = LocalFileStorage(tmp_path)
    task = pending("old")
    task.start(NOW)
    task.fail("模拟失败", NOW - timedelta(hours=100))

    class ChangedDuringPurge(InMemoryTaskRepository):
        """list_all 给出旧快照，复核时任务已被续传（版本变化且回到非终态）。"""

        def __init__(self) -> None:
            super().__init__()
            self.add(task)
            self._stale_snapshot = task
            self._flipped = False

        def list_all(self):
            return [self._stale_snapshot]

        def get(self, task_id):
            if not self._flipped:
                self._flipped = True
                fresh = super().get(task_id)
                fresh.requeue(NOW)
                super().update(fresh)
            return super().get(task_id)

    tasks = ChangedDuringPurge()

    PurgeExpiredResultsUseCase(storage, storage, tasks, lambda: NOW).purge_stale(3600, set())

    assert tasks.get("old").status is TaskStatus.PENDING
