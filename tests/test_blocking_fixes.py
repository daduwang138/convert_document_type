from __future__ import annotations

import os
import time
from datetime import UTC, datetime
from pathlib import Path
from threading import Event, Thread

import pytest

from convert_tool.application.use_cases.expiration import PurgeExpiredResultsUseCase
from convert_tool.application.use_cases.queries import LocateResultUseCase
from convert_tool.config.settings import Settings
from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import TaskNotFoundError
from convert_tool.domain.value_objects import (
    Document,
    FileFormat,
    TaskStatus,
)
from convert_tool.infrastructure.concurrency import (
    InstanceAlreadyRunningError,
    SingleInstanceGuard,
)
from convert_tool.infrastructure.execution.gated_executor import GatedTaskExecutor
from convert_tool.infrastructure.persistence.json_task_repository import (
    JsonFileTaskRepository,
)
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from convert_tool.interfaces.http.container import Container

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 1, 1, tzinfo=UTC)


class RecordingGate:
    def __init__(self) -> None:
        self.events: list[str] = []

    def acquire(self) -> None:
        self.events.append("acquire")

    def release(self) -> None:
        self.events.append("release")


def settings_for(tmp_path: Path) -> Settings:
    return Settings(
        storage_dir=tmp_path / "storage",
        web_dir=tmp_path / "web",
        open_browser=False,
    )


def new_task(task_id: str = "t1") -> ConversionTask:
    return ConversionTask.create(
        task_id,
        Document("src", "a.txt", FileFormat("txt"), 1),
        FileFormat("pdf"),
        NOW,
    )


def test_deferred_work_is_one_shot():
    gate = RecordingGate()
    executor = GatedTaskExecutor(gate)
    calls: list[str] = []
    work = executor.deferred(lambda: calls.append("done"))

    assert executor.pending == 1
    assert executor.running == 0
    work()
    work()

    assert calls == ["done"]
    assert executor.active == 0
    assert gate.events == ["acquire", "release"]


def test_abandon_pending_cancels_unstarted_work():
    executor = GatedTaskExecutor(RecordingGate())
    calls: list[str] = []
    work = executor.deferred(lambda: calls.append("done"))

    assert executor.abandon_pending() == 1
    assert executor.drain(timeout=0.01) is True
    work()

    assert calls == []
    assert work.state == "cancelled"
    assert executor.active == 0


def test_failed_gate_acquire_does_not_leak_counts():
    class FailingGate:
        def acquire(self):
            raise RuntimeError("no slot")

        def release(self):
            pass

    executor = GatedTaskExecutor(FailingGate())
    with pytest.raises(RuntimeError, match="no slot"):
        executor.run(lambda: None)

    assert executor.active == 0
    assert executor.drain(timeout=0.01) is True


def test_close_keeps_lock_when_background_is_still_running(tmp_path):
    container = Container(settings_for(tmp_path))
    container.start()
    started = Event()
    release = Event()

    def long_work():
        started.set()
        release.wait(5)

    work = container.executor.deferred(long_work)
    thread = Thread(target=work)
    thread.start()
    assert started.wait(2)

    try:
        assert container.close(timeout=0.01) is False
        with pytest.raises(InstanceAlreadyRunningError):
            SingleInstanceGuard(tmp_path / "storage" / "instance.lock").acquire()
    finally:
        release.set()
        thread.join(timeout=5)
        container._instance_guard.release()


def test_close_abandons_unstarted_work_and_releases_lock(tmp_path):
    container = Container(settings_for(tmp_path))
    container.start()
    work = container.executor.deferred(lambda: None)

    assert container.close(timeout=0.01) is True
    assert work.state == "cancelled"

    guard = SingleInstanceGuard(tmp_path / "storage" / "instance.lock")
    guard.acquire()
    guard.release()


def test_lifespan_delegates_shutdown_to_container():
    source = (ROOT / "convert_tool" / "interfaces" / "http" / "app.py").read_text(encoding="utf-8")
    assert "container.close(timeout=30.0)" in source
    assert "container.executor.drain" not in source


def completed_task_with_blob(storage: LocalFileStorage, tasks: JsonFileTaskRepository):
    task = new_task()
    task.start(NOW)
    task.complete(Document("t1", "a.pdf", FileFormat("pdf"), 9), NOW)
    tasks.add(task)
    result_path = storage.path_of(task.result)
    result_path.write_bytes(b"%PDF-1.4")
    return task, result_path


def test_expiration_converges_task_metadata_with_blob(tmp_path):
    storage = LocalFileStorage(tmp_path / "blobs")
    tasks = JsonFileTaskRepository(tmp_path / "tasks.json")
    cleanup = PurgeExpiredResultsUseCase(storage, storage, tasks, lambda: NOW)
    _, result_path = completed_task_with_blob(storage, tasks)
    stale = time.time() - 10_000
    os.utime(result_path, (stale, stale))

    removed = cleanup.purge_stale(1.0, set())

    assert removed == 1
    loaded = tasks.get("t1")
    assert loaded.status is TaskStatus.EXPIRED
    assert loaded.result is None
    assert loaded.error_code == "result_expired"
    assert "过期" in loaded.error
    with pytest.raises(TaskNotFoundError, match="过期"):
        LocateResultUseCase(tasks, storage).execute("t1")


def test_expiration_leaves_live_results_untouched(tmp_path):
    storage = LocalFileStorage(tmp_path / "blobs")
    tasks = JsonFileTaskRepository(tmp_path / "tasks.json")
    cleanup = PurgeExpiredResultsUseCase(storage, storage, tasks, lambda: NOW)
    completed_task_with_blob(storage, tasks)

    assert cleanup.purge_stale(3600, set()) == 0
    loaded = tasks.get("t1")
    assert loaded.status is TaskStatus.COMPLETED
    assert loaded.result is not None
    assert loaded.error_code is None


def test_janitor_runs_unified_cleanup(tmp_path):
    container = Container(settings_for(tmp_path))
    try:
        assert isinstance(container.cleanup, PurgeExpiredResultsUseCase)
        assert container._janitor._storage is container.cleanup
    finally:
        container.close()


def test_interrupt_on_terminal_task_is_no_op():
    task = new_task()
    task.set_stages((("detect", "检测"),), NOW)
    task.start(NOW)
    task.complete(Document("t1", "a.pdf", FileFormat("pdf"), 9), NOW)
    stages_before = task.stages

    task.interrupt("服务重启导致任务中断，请重新提交", NOW)

    assert task.status is TaskStatus.COMPLETED
    assert task.error is None
    assert task.error_code is None
    assert task.stages == stages_before
