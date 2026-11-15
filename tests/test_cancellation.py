from __future__ import annotations

import io
from datetime import datetime, timezone
from pathlib import Path

import pytest

from convert_tool.application.dto import SourceContent
from convert_tool.application.use_cases.cancellation import CancelTaskUseCase
from convert_tool.application.use_cases.conversion import ExecuteConversionUseCase
from convert_tool.application.use_cases.ocr_pipeline import OcrPipelineUseCase
from convert_tool.config.settings import Settings
from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import TaskNotFoundError
from convert_tool.domain.value_objects import (
    Document,
    FileFormat,
    OcrStatus,
    TaskStatus,
)
from convert_tool.infrastructure.persistence.json_task_repository import (
    JsonFileTaskRepository,
)
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from convert_tool.interfaces.http.container import Container
from convert_tool.interfaces.http.dependencies import ApiDependencies
from convert_tool.interfaces.http.routers import cancel_task

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def settings_for(tmp_path: Path) -> Settings:
    return Settings(
        storage_dir=tmp_path / "storage",
        web_dir=tmp_path / "web",
        open_browser=False,
    )


def new_task(task_id: str = "t1", target: str = "docx") -> ConversionTask:
    return ConversionTask.create(
        task_id,
        Document("src", "a.txt", FileFormat("txt"), 1),
        FileFormat(target),
        NOW,
    )


class SpyRunner:
    def __init__(self) -> None:
        self.calls = 0

    def run(self, task: ConversionTask) -> Document:
        self.calls += 1
        return Document(task.id, "out.docx", FileFormat("docx"), 10)


class StubEngine:
    @property
    def status(self) -> OcrStatus:
        return OcrStatus("fake", True)


class StubAnalyzer:
    def analyze(self, document):
        raise AssertionError("取消后不应执行检测")


class StubWriter:
    def write(self, document, pages, ref, target):
        raise AssertionError("取消后不应写出结果")


def pdf_source() -> SourceContent:
    data = b"%PDF-1.4 sample"
    return SourceContent("a.pdf", io.BytesIO(data), len(data))


def test_cancel_marks_pending_task_only_once(tmp_path):
    tasks = JsonFileTaskRepository(tmp_path / "tasks.json")
    tasks.add(new_task())
    use_case = CancelTaskUseCase(tasks, lambda: NOW)

    first = use_case.execute("t1")
    second = use_case.execute("t1")

    assert first.cancel_requested is True
    assert first.status == "pending"
    assert second.cancel_requested is True
    assert tasks.get("t1").cancel_requested is True


def test_cancel_is_noop_for_terminal_task(tmp_path):
    tasks = JsonFileTaskRepository(tmp_path / "tasks.json")
    task = new_task()
    task.start(NOW)
    task.complete(Document("t1", "out.docx", FileFormat("docx"), 5), NOW)
    tasks.add(task)

    snapshot = CancelTaskUseCase(tasks, lambda: NOW).execute("t1")

    assert snapshot.status == "completed"
    assert snapshot.cancel_requested is False


def test_cancel_rejects_unknown_task(tmp_path):
    tasks = JsonFileTaskRepository(tmp_path / "tasks.json")
    with pytest.raises(TaskNotFoundError):
        CancelTaskUseCase(tasks, lambda: NOW).execute("missing")


def test_conversion_skips_runner_when_cancelled(tmp_path):
    tasks = JsonFileTaskRepository(tmp_path / "tasks.json")
    tasks.add(new_task())
    CancelTaskUseCase(tasks, lambda: NOW).execute("t1")
    runner = SpyRunner()

    ExecuteConversionUseCase(tasks, runner, lambda: NOW).execute("t1")

    loaded = tasks.get("t1")
    assert runner.calls == 0
    assert loaded.status is TaskStatus.FAILED
    assert loaded.error_code == "task_cancelled"
    assert loaded.cancel_requested is False


def test_ocr_pipeline_converges_when_cancelled_before_start(tmp_path):
    storage = LocalFileStorage(tmp_path)
    tasks = JsonFileTaskRepository(tmp_path / "tasks.json")
    pipeline = OcrPipelineUseCase(
        storage,
        tasks,
        StubAnalyzer(),
        StubEngine(),
        StubWriter(),
        lambda: NOW,
        lambda: "task-1",
    )
    task_id = pipeline.create([pdf_source()], FileFormat("txt"))
    CancelTaskUseCase(tasks, lambda: NOW).execute(task_id)

    pipeline.execute(task_id)

    loaded = tasks.get(task_id)
    assert loaded.status is TaskStatus.FAILED
    assert loaded.error_code == "task_cancelled"
    assert loaded.cancel_requested is False
    assert loaded.current_stage is None
    assert all(stage.status.value == "failed" for stage in loaded.stages)


def test_cancel_route_returns_updated_snapshot(tmp_path):
    container = Container(settings_for(tmp_path))
    try:
        container._tasks.add(new_task())
        response = cancel_task("t1", container.api)
        assert response.cancel_requested is True
        assert response.status == "pending"
        assert container._tasks.get("t1").cancel_requested is True
    finally:
        container.close()


def test_api_facade_exposes_cancel_use_case(tmp_path):
    container = Container(settings_for(tmp_path))
    try:
        assert isinstance(container.api, ApiDependencies)
        assert container.api.cancel_task is container.cancel_task
    finally:
        container.close()


def test_frontend_cancellation_and_polling_limits():
    source = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    for needle in (
        "/api/tasks/${id}/cancel",
        "function cancelTask(",
        "AbortController",
        "MAX_POLL_FAILURES",
        "pollDelay(",
        "visibilitychange",
        "pagehide",
        "error.name === 'AbortError'",
        "setTimeout(poll, 800)",
    ):
        assert needle in source
    assert "setInterval" not in source
