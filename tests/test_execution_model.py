from __future__ import annotations

import io
from pathlib import Path

import pytest
from fastapi import BackgroundTasks, UploadFile

from convert_tool.config.settings import Settings
from convert_tool.domain.exceptions import OcrUnavailableError
from convert_tool.infrastructure.converters.pdf import _pymupdf
from convert_tool.infrastructure.execution.gated_executor import GatedTaskExecutor
from convert_tool.interfaces.http.container import Container
from convert_tool.interfaces.http.routers import (
    analyze_document,
    create_conversions,
    create_ocr_pipeline,
    run_ocr,
)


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
            run_ocr(container, [upload_pdf(pdf)], "pdf")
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
        result = analyze_document(container, [upload_pdf(pdf)])
        assert result.page_count == 1
        assert gate.events == ["acquire", "release"]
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
        create_conversions(batch_background, container, [upload_pdf(pdf)], "txt")
        assert len(batch_background.tasks) == 1
        assert container.executor.active == 1
        for pending in batch_background.tasks:
            pending.func(*pending.args, **pending.kwargs)
        assert gate.events == ["acquire", "release"]

        ocr_background = BackgroundTasks()
        with pytest.raises(OcrUnavailableError):
            create_ocr_pipeline(ocr_background, container, [upload_pdf(pdf)], "pdf")
        assert len(ocr_background.tasks) == 0
    finally:
        container.close()
