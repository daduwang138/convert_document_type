from __future__ import annotations

import io
import threading
import time
import zipfile

import pytest

from convert_tool.application.dto import SourceContent
from convert_tool.application.use_cases.conversion import (
    CreateConversionBatchUseCase,
    ExecuteConversionUseCase,
)
from convert_tool.application.use_cases.queries import (
    BuildResultArchiveUseCase,
    ListCapabilitiesUseCase,
    QueryTasksUseCase,
)
from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import TaskNotFoundError, UnsupportedConversionError
from convert_tool.domain.services import ConversionPolicy
from convert_tool.domain.value_objects import Document, FileFormat, TaskStatus
from convert_tool.infrastructure.archiving import ZipArchiveWriter
from tests.fixtures.in_memory_task_repository import (
    InMemoryTaskRepository,
)

from .conftest import FakeCatalog, FakeRunner, FakeStorage, capability


def source(name: str, content: bytes = b"hello") -> SourceContent:
    return SourceContent(name=name, stream=io.BytesIO(content), size=len(content))


def test_batch_validates_every_source_before_persisting(clock, ids):
    catalog = FakeCatalog([capability("txt", "docx")])
    storage, tasks = FakeStorage(), InMemoryTaskRepository()
    use_case = CreateConversionBatchUseCase(ConversionPolicy(catalog), storage, tasks, clock, ids)

    with pytest.raises(UnsupportedConversionError):
        use_case.execute([source("a.txt"), source("b.pdf")], FileFormat("docx"))

    assert tasks.list_all() == []
    assert storage.blobs == {}


def test_batch_creates_one_task_per_file(clock, ids):
    catalog = FakeCatalog([capability("txt", "docx")])
    storage, tasks = FakeStorage(), InMemoryTaskRepository()
    use_case = CreateConversionBatchUseCase(ConversionPolicy(catalog), storage, tasks, clock, ids)

    task_ids = use_case.execute([source("a.txt"), source("b.txt")], FileFormat("docx"))

    assert len(task_ids) == 2
    assert sorted(task.id for task in tasks.list_all()) == sorted(task_ids)


def test_unavailable_capability_is_rejected(clock, ids):
    catalog = FakeCatalog([capability("pdf", "docx", available=False)])
    storage, tasks = FakeStorage(), InMemoryTaskRepository()
    use_case = CreateConversionBatchUseCase(ConversionPolicy(catalog), storage, tasks, clock, ids)

    with pytest.raises(UnsupportedConversionError, match="依赖未就绪"):
        use_case.execute([source("a.pdf")], FileFormat("docx"))


def test_execute_marks_task_completed(clock):
    tasks = InMemoryTaskRepository()
    task = ConversionTask.create(
        "task-1", Document("src", "a.txt", FileFormat("txt"), 5), FileFormat("docx"), clock()
    )
    tasks.add(task)
    runner = FakeRunner()

    ExecuteConversionUseCase(tasks, runner, clock).execute("task-1")

    saved = tasks.get("task-1")
    assert saved.status is TaskStatus.COMPLETED
    assert saved.progress == 100
    assert saved.result.name == "result.docx"
    assert runner.calls == ["task-1"]


def test_execute_marks_task_failed(clock):
    tasks = InMemoryTaskRepository()
    task = ConversionTask.create(
        "task-1", Document("src", "a.txt", FileFormat("txt"), 5), FileFormat("docx"), clock()
    )
    tasks.add(task)

    ExecuteConversionUseCase(tasks, FakeRunner(ValueError("boom")), clock).execute("task-1")

    saved = tasks.get("task-1")
    assert saved.status is TaskStatus.FAILED
    assert "boom" in saved.error


def test_run_batch_is_idempotent(clock):
    tasks = InMemoryTaskRepository()
    task = ConversionTask.create(
        "task-1", Document("src", "a.txt", FileFormat("txt"), 5), FileFormat("docx"), clock()
    )
    tasks.add(task)
    runner = FakeRunner()
    batch = ExecuteConversionUseCase(tasks, runner, clock)

    batch.execute_batch(["task-1", "task-1"])

    assert runner.calls == ["task-1"]


def _pending_tasks(clock, count: int):
    tasks = InMemoryTaskRepository()
    ids = []
    for index in range(count):
        task = ConversionTask.create(
            f"task-{index}",
            Document("src", "a.txt", FileFormat("txt"), 5),
            FileFormat("docx"),
            clock(),
        )
        tasks.add(task)
        ids.append(task.id)
    return tasks, ids


def test_batch_does_not_hold_a_slot_for_itself(clock):
    """批次不独占槽位：闸门只有 1 个槽位时，批内多个任务各自申请、依次完成。

    若批次登记时整段持有闸门，批内任务将永远等不到那唯一的槽位（死锁）。
    """
    from convert_tool.infrastructure.concurrency import SemaphoreGate
    from convert_tool.infrastructure.execution.gated_executor import GatedTaskExecutor

    tasks, ids = _pending_tasks(clock, 3)
    runner = FakeRunner()
    executor = GatedTaskExecutor(SemaphoreGate(1))
    batch = ExecuteConversionUseCase(
        tasks, runner, clock, run_task=executor.run, batch_workers=len(ids)
    )

    finished: list[bool] = []
    worker = threading.Thread(
        target=lambda: (batch.execute_batch(ids), finished.append(True)), daemon=True
    )
    worker.start()
    worker.join(timeout=15)

    assert finished, "批次占着唯一槽位，批内任务无法申请闸门"
    assert sorted(runner.calls) == sorted(ids)
    assert all(tasks.get(task_id).status is TaskStatus.COMPLETED for task_id in ids)


def test_batch_parallelism_is_bounded_by_gate(clock):
    """批内并发再高，同时在跑的任务数也不超过闸门上限。"""
    from convert_tool.infrastructure.concurrency import SemaphoreGate
    from convert_tool.infrastructure.execution.gated_executor import GatedTaskExecutor

    class SlowRunner:
        def __init__(self) -> None:
            self.calls: list[str] = []
            self._lock = threading.Lock()
            self.active = 0
            self.peak = 0

        def run(self, task) -> Document:
            with self._lock:
                self.active += 1
                self.peak = max(self.peak, self.active)
                self.calls.append(task.id)
            time.sleep(0.05)
            with self._lock:
                self.active -= 1
            return Document(task.id, f"result.{task.target_format}", task.target_format, 12)

    tasks, ids = _pending_tasks(clock, 6)
    runner = SlowRunner()
    executor = GatedTaskExecutor(SemaphoreGate(2))
    batch = ExecuteConversionUseCase(tasks, runner, clock, run_task=executor.run, batch_workers=6)

    batch.execute_batch(ids)

    assert sorted(runner.calls) == sorted(ids)
    assert runner.peak == 2


def test_execute_unknown_task_raises(clock):
    tasks = InMemoryTaskRepository()
    with pytest.raises(TaskNotFoundError):
        ExecuteConversionUseCase(tasks, FakeRunner(), clock).execute("missing")


def test_capabilities_are_sorted():
    catalog = FakeCatalog([capability("pdf", "txt"), capability("csv", "xlsx")])
    result = ListCapabilitiesUseCase(catalog).execute()
    assert [(item.source, item.target) for item in result] == [
        ("csv", "xlsx"),
        ("pdf", "txt"),
    ]


def test_query_tasks_filters_by_ids(clock):
    tasks = InMemoryTaskRepository()
    for name in ("a", "b"):
        tasks.add(
            ConversionTask.create(
                name,
                Document("src", f"{name}.txt", FileFormat("txt"), 1),
                FileFormat("docx"),
                clock(),
            )
        )
    result = QueryTasksUseCase(tasks).execute(["a"])
    assert [item.id for item in result] == ["a"]


def test_query_by_ids_skips_full_scan(clock):
    class SpyRepository(InMemoryTaskRepository):
        def __init__(self) -> None:
            super().__init__()
            self.list_all_calls = 0

        def list_all(self):
            self.list_all_calls += 1
            return super().list_all()

    tasks = SpyRepository()
    for name in ("a", "b"):
        tasks.add(
            ConversionTask.create(
                name,
                Document("src", f"{name}.txt", FileFormat("txt"), 1),
                FileFormat("docx"),
                clock(),
            )
        )
    use_case = QueryTasksUseCase(tasks)

    assert [item.id for item in use_case.execute(["b"])] == ["b"]
    assert tasks.list_all_calls == 0
    assert len(use_case.execute()) == 2
    assert tasks.list_all_calls == 1


def test_query_limit_skips_full_scan(clock):
    class SpyRepository(InMemoryTaskRepository):
        def __init__(self) -> None:
            super().__init__()
            self.list_all_calls = 0
            self.recent_limit = None

        def list_all(self):
            self.list_all_calls += 1
            return super().list_all()

        def list_recent(self, limit):
            self.recent_limit = limit
            return super().list_recent(limit)

    tasks = SpyRepository()
    for name in ("a", "b", "c"):
        tasks.add(
            ConversionTask.create(
                name,
                Document("src", f"{name}.txt", FileFormat("txt"), 1),
                FileFormat("docx"),
                clock(),
            )
        )

    assert len(QueryTasksUseCase(tasks).execute(limit=2)) == 2
    assert tasks.list_all_calls == 0
    assert tasks.recent_limit == 2


def test_archive_contains_only_completed_results(clock):
    storage, tasks = FakeStorage(), InMemoryTaskRepository()
    storage.blobs["result-1"] = b"converted"
    completed = ConversionTask.create(
        "task-1", Document("src", "a.txt", FileFormat("txt"), 1), FileFormat("docx"), clock()
    )
    completed.start(clock())
    completed.complete(Document("result-1", "a.docx", FileFormat("docx"), 9), clock())
    tasks.add(completed)
    tasks.add(
        ConversionTask.create(
            "task-2", Document("src", "b.txt", FileFormat("txt"), 1), FileFormat("docx"), clock()
        )
    )

    stream, filename = BuildResultArchiveUseCase(tasks, ZipArchiveWriter(storage)).execute(
        ["task-1", "task-2"]
    )

    assert filename.endswith(".zip")
    with zipfile.ZipFile(stream) as archive:
        assert archive.namelist() == ["a.docx"]
        assert archive.read("a.docx") == b"converted"
    stream.close()
