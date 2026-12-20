from __future__ import annotations

import json
import threading
import time
from datetime import timedelta
from types import SimpleNamespace

from starlette.requests import Request

from convert_tool.application.use_cases.conversion import (
    ExecuteConversionUseCase,
)
from convert_tool.application.use_cases.expiration import PurgeExpiredResultsUseCase
from convert_tool.application.use_cases.recovery import RecoverInterruptedTasksUseCase
from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import ConcurrentTaskUpdateError, TaskCancelledError
from convert_tool.domain.value_objects import Document, FileFormat, TaskStatus
from convert_tool.infrastructure.ocr.runtime import RuntimeOcrEngine
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from convert_tool.interfaces.http.app import _domain_error_handler
from convert_tool.interfaces.http.dependencies import ApiDependencies
from tests.conftest import NOW
from tests.fixtures.in_memory_task_repository import (
    InMemoryTaskRepository,
)

OLD = NOW - timedelta(hours=100)


def pending_task(task_id: str = "t1") -> ConversionTask:
    return ConversionTask.create(
        task_id,
        Document("src", "a.txt", FileFormat("txt"), 1),
        FileFormat("pdf"),
        NOW,
    )


def result_for(task_id: str) -> Document:
    return Document(task_id, "out.pdf", FileFormat("pdf"), 10)


class BumpVersionRunner:
    def __init__(self, tasks):
        self._tasks = tasks

    def run(self, task):
        stored = self._tasks.get(task.id)
        expected = stored.version
        stored.advance(50, NOW)
        self._tasks.update(stored, expected_version=expected)
        return result_for(task.id)


class CancelDuringRun:
    def __init__(self, tasks):
        self._tasks = tasks

    def run(self, task):
        stored = self._tasks.get(task.id)
        expected = stored.version
        stored.request_cancel(NOW)
        self._tasks.update(stored, expected_version=expected)
        return result_for(task.id)


class ConflictRepository(InMemoryTaskRepository):
    def update(self, task, expected_version=None):
        raise ConcurrentTaskUpdateError("模拟并发写入")


class StubEngine:
    @property
    def status(self):
        return SimpleNamespace(available=True, reason="", engine="stub")

    def recognize(self, document):
        return ()


def test_cas_conflict_replays_completed_result():
    tasks = InMemoryTaskRepository()
    tasks.add(pending_task())

    ExecuteConversionUseCase(tasks, BumpVersionRunner(tasks), lambda: NOW).execute("t1")

    loaded = tasks.get("t1")
    assert loaded.status is TaskStatus.COMPLETED
    assert loaded.result is not None
    assert loaded.error_code is None


def test_cas_conflict_with_cancellation_converges_to_cancelled():
    tasks = InMemoryTaskRepository()
    tasks.add(pending_task())

    ExecuteConversionUseCase(tasks, CancelDuringRun(tasks), lambda: NOW).execute("t1")

    loaded = tasks.get("t1")
    assert loaded.status is TaskStatus.FAILED
    assert loaded.error_code == "task_cancelled"
    assert loaded.cancel_requested is False


def test_cleanup_skips_conflicting_task_but_still_purges(tmp_path):
    storage = LocalFileStorage(tmp_path)
    tasks = ConflictRepository()
    stale = pending_task("stale")
    stale.start(OLD)
    stale.complete(result_for("stale"), OLD)
    tasks.add(stale)
    live = pending_task("live")
    live.start(NOW)
    live.complete(result_for("live"), NOW)
    tasks.add(live)

    removed = PurgeExpiredResultsUseCase(
        storage, storage, tasks, lambda: NOW, retention_seconds=72 * 3600
    ).purge_stale(3600, set())

    assert isinstance(removed, int)
    assert tasks.get("stale") is None
    assert tasks.get("live") is not None


def test_recovery_skips_conflicting_task_without_aborting():
    tasks = ConflictRepository()
    task = pending_task()
    task.start(NOW)
    tasks.add(task)

    count = RecoverInterruptedTasksUseCase(tasks, lambda: NOW).execute()

    assert count == 0
    assert len(tasks.list_all()) == 1


def test_runtime_probe_does_not_serialize_concurrent_readers():
    calls: list[int] = []

    def factory():
        calls.append(1)
        time.sleep(0.2)
        return StubEngine()

    runtime = RuntimeOcrEngine(factory, ttl_seconds=0.0)
    runtime.snapshot()
    threads = [threading.Thread(target=lambda: runtime.status) for _ in range(8)]
    started = time.perf_counter()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    elapsed = time.perf_counter() - started

    # 耗时阈值在高负载下不够可靠：真正要保证的是 8 个并发读者共用一次探测
    # （加上开头 snapshot 触发的那次，工厂总共只被调用 2 次）。
    assert len(calls) == 2
    assert elapsed < 1.0


def test_runtime_probe_failure_is_shared_not_rebuilt_per_waiter():
    calls: list[int] = []

    def factory():
        calls.append(1)
        time.sleep(0.1)
        raise RuntimeError("boom")

    runtime = RuntimeOcrEngine(factory, ttl_seconds=60.0)
    failures: list[str] = []

    def probe():
        try:
            runtime.status
        except RuntimeError as error:
            failures.append(str(error))

    threads = [threading.Thread(target=probe) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(failures) == 6
    assert len(calls) == 1  # 所有等待者复用 owner 的失败，不各自重建


def test_internal_signals_are_not_client_http_errors():
    handler = _domain_error_handler()
    request = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/api/health",
            "raw_path": b"/api/health",
            "query_string": b"",
            "headers": [],
            "root_path": "",
            "scheme": "http",
            "server": ("testserver", 80),
            "client": ("127.0.0.1", 1),
        }
    )

    for error in (TaskCancelledError("cancelled"), ConcurrentTaskUpdateError("conflict")):
        response = handler(request, error)
        assert response.status_code == 500
        assert json.loads(response.body)["error"]["code"] == "internal_error"


class FailingRunner:
    def run(self, task):
        raise RuntimeError("boom")


class ConflictOnceRepository(InMemoryTaskRepository):
    """第一次 CAS 写入失败并推进存储版本，模拟收敛落库时的并发推进。"""

    def __init__(self):
        super().__init__()
        self.conflicted = False

    def update(self, task, expected_version=None):
        if not self.conflicted:
            self.conflicted = True
            stored = self._items[task.id]
            stored.version += 1
            raise ConcurrentTaskUpdateError("模拟并发写入")
        super().update(task, expected_version)


def test_failure_convergence_retries_on_cas_conflict():
    tasks = ConflictOnceRepository()
    tasks.add(pending_task())

    ExecuteConversionUseCase(tasks, FailingRunner(), lambda: NOW).execute("t1")

    loaded = tasks.get("t1")
    assert loaded.status is TaskStatus.FAILED
    assert loaded.error_code == "RuntimeError"


def test_failure_convergence_gives_up_without_raising():
    tasks = ConflictRepository()
    task = pending_task()
    tasks.add(task)

    ExecuteConversionUseCase(tasks, FailingRunner(), lambda: NOW).execute("t1")

    # 每次写入都冲突：启动态也没能落库，任务保持 PENDING，但不得向外抛异常。
    assert tasks.get("t1").status is TaskStatus.PENDING


def test_api_dependencies_is_a_plain_dataclass_contract():
    fields = ApiDependencies.__dataclass_fields__
    # 字段类型在 `from __future__ import annotations` 下以字符串形式保存。
    assert fields["create_batch"].type == "CreateConversionBatchUseCase"
    assert fields["run_batch"].type == "ExecuteConversionUseCase"
