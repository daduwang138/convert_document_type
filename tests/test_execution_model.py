from __future__ import annotations

import io
from pathlib import Path

import pytest
from fastapi import BackgroundTasks, UploadFile

from convert_tool.domain.exceptions import OcrUnavailableError, QueueFullError
from convert_tool.infrastructure.converters.pdf import _pymupdf
from convert_tool.infrastructure.execution.gated_executor import GatedTaskExecutor
from convert_tool.interfaces.http.container import Container
from convert_tool.interfaces.http.routers import (
    MAX_ACTIVE_BATCHES,
    analyze_uploads,
    ocr_uploads,
    schedule_conversions,
    schedule_ocr_pipeline,
)
from tests.conftest import settings_for


class RecordingGate:
    def __init__(self) -> None:
        self.events: list[str] = []

    def acquire(self) -> None:
        self.events.append("acquire")

    def release(self) -> None:
        self.events.append("release")


def make_pdf(path: Path) -> None:
    pymupdf = _pymupdf()
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 200), "content")
    document.save(path)
    document.close()


def upload_pdf(path: Path) -> UploadFile:
    return UploadFile(
        file=io.BytesIO(path.read_bytes()),
        filename="a.pdf",
        size=path.stat().st_size,
    )


def test_run_returns_result_and_uses_gate():
    gate = RecordingGate()
    executor = GatedTaskExecutor(gate)

    assert executor.run(lambda: 42) == 42
    assert gate.events == ["acquire", "release"]


def test_deferred_counts_before_execution():
    gate = RecordingGate()
    executor = GatedTaskExecutor(gate)
    seen: list[str] = []

    wrapper = executor.deferred(lambda: seen.append("done"))

    assert executor.active == 1
    assert gate.events == []
    wrapper()
    assert seen == ["done"]
    assert executor.active == 0
    assert gate.events == ["acquire", "release"]


def test_ungated_deferred_leaves_gate_to_inner_tasks():
    """批类型登记不占闸门：槽位留给批内每个任务自己申请。"""
    gate = RecordingGate()
    executor = GatedTaskExecutor(gate)
    seen: list[str] = []

    wrapper = executor.deferred(lambda: seen.append("batch"), gated=False)

    assert executor.active == 1
    wrapper()
    assert seen == ["batch"]
    assert gate.events == []
    assert executor.active == 0


def test_drain_reports_outstanding_work():
    gate = RecordingGate()
    executor = GatedTaskExecutor(gate)
    wrapper = executor.deferred(lambda: None)

    assert executor.drain(timeout=0.01) is False
    wrapper()
    assert executor.drain(timeout=1.0) is True


def test_gate_is_released_when_deferred_work_fails():
    gate = RecordingGate()
    executor = GatedTaskExecutor(gate)

    def boom():
        raise RuntimeError("boom")

    wrapper = executor.deferred(boom)
    with pytest.raises(RuntimeError):
        wrapper()
    assert gate.events == ["acquire", "release"]
    assert executor.active == 0


def test_container_close_drains_before_releasing_lock(tmp_path, monkeypatch):
    container = Container(settings_for(tmp_path))
    calls: list[float | None] = []
    monkeypatch.setattr(
        container.executor,
        "drain",
        lambda timeout=None: calls.append(timeout) or True,
    )

    container.close()

    assert calls == [5.0]


def test_sync_ocr_route_is_gated(tmp_path, monkeypatch):
    pdf = tmp_path / "a.pdf"
    make_pdf(pdf)
    container = Container(settings_for(tmp_path))
    gate = RecordingGate()
    container.executor = GatedTaskExecutor(gate)

    def unavailable(*args, **kwargs):
        raise OcrUnavailableError("模拟 OCR 不可用")

    monkeypatch.setattr(container.run_ocr, "execute", unavailable)
    try:
        with pytest.raises(OcrUnavailableError):
            ocr_uploads(container, [upload_pdf(pdf)], "pdf")
        assert gate.events == ["acquire", "release"]
    finally:
        container.close()


def test_analysis_route_is_gated(tmp_path):
    pdf = tmp_path / "a.pdf"
    make_pdf(pdf)
    container = Container(settings_for(tmp_path))
    gate = RecordingGate()
    container.executor = GatedTaskExecutor(gate)
    try:
        result = analyze_uploads(container, [upload_pdf(pdf)])
        assert result.page_count == 1
        assert gate.events == ["acquire", "release"]
    finally:
        container.close()


def _full_container(tmp_path) -> Container:
    container = Container(settings_for(tmp_path))
    for _ in range(MAX_ACTIVE_BATCHES):
        container.executor.deferred(lambda: None)
    return container


def test_sync_ocr_route_rejected_when_queue_full(tmp_path):
    pdf = tmp_path / "a.pdf"
    make_pdf(pdf)
    container = _full_container(tmp_path)
    try:
        with pytest.raises(QueueFullError):
            ocr_uploads(container, [upload_pdf(pdf)], "pdf")
    finally:
        container.close()


def test_analysis_route_rejected_when_queue_full(tmp_path):
    pdf = tmp_path / "a.pdf"
    make_pdf(pdf)
    container = _full_container(tmp_path)
    try:
        with pytest.raises(QueueFullError):
            analyze_uploads(container, [upload_pdf(pdf)])
    finally:
        container.close()


def test_background_routes_register_deferred_work(tmp_path, monkeypatch):
    pdf = tmp_path / "a.pdf"
    make_pdf(pdf)
    container = Container(settings_for(tmp_path))
    gate = RecordingGate()
    container.executor = GatedTaskExecutor(gate)

    def unavailable(*args, **kwargs):
        raise OcrUnavailableError("模拟 OCR 不可用")

    monkeypatch.setattr(container.ocr_pipeline, "create", unavailable)
    try:
        batch_background = BackgroundTasks()
        schedule_conversions(batch_background, container, [upload_pdf(pdf)], "txt")
        assert len(batch_background.tasks) == 1
        assert container.executor.active == 1
        for pending in batch_background.tasks:
            pending.func(*pending.args, **pending.kwargs)
        # 批次本身不占闸门：槽位由批内每个任务经 run_task 各自申请。
        assert gate.events == []
        assert container.executor.active == 0

        ocr_background = BackgroundTasks()
        with pytest.raises(OcrUnavailableError):
            schedule_ocr_pipeline(ocr_background, container, [upload_pdf(pdf)], "pdf")
        assert len(ocr_background.tasks) == 0
    finally:
        container.close()


def test_execute_batch_uses_daemon_workers(tmp_path):
    import threading

    from convert_tool.application.use_cases.conversion import ExecuteConversionUseCase
    from convert_tool.domain.entities import ConversionTask
    from convert_tool.domain.value_objects import Document, FileFormat
    from tests.conftest import NOW
    from tests.fixtures.in_memory_task_repository import InMemoryTaskRepository

    class RecordingRunner:
        def __init__(self) -> None:
            self.daemon: list[bool] = []
            self.names: list[str] = []

        def run(self, task, on_progress=None):
            self.daemon.append(threading.current_thread().daemon)
            self.names.append(threading.current_thread().name)
            return Document(task.id, "out.txt", task.target_format, 1)

    tasks = InMemoryTaskRepository()
    for task_id in ("t1", "t2"):
        tasks.add(
            ConversionTask.create(
                task_id,
                Document(f"src-{task_id}", "a.pdf", FileFormat("pdf"), 1),
                FileFormat("txt"),
                NOW,
            )
        )
    runner = RecordingRunner()
    use_case = ExecuteConversionUseCase(tasks, runner, lambda: NOW, batch_workers=2)

    use_case.execute_batch(["t1", "t2"])

    assert sorted(runner.daemon) == [True, True]
    assert all(name.startswith("convert-batch-") for name in runner.names)
    assert {tasks.get("t1").status.value, tasks.get("t2").status.value} == {"completed"}
