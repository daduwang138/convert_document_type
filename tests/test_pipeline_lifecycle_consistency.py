from __future__ import annotations

import asyncio
import io
import os
import time
from pathlib import Path

from fastapi import UploadFile

from convert_tool.application.dto import SourceContent
from convert_tool.application.use_cases.ocr_pipeline import OcrPipelineUseCase
from convert_tool.application.use_cases.recovery import RecoverInterruptedTasksUseCase
from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.value_objects import (
    Document,
    FileFormat,
    OcrLine,
    OcrPage,
    OcrStatus,
    StageStatus,
    TaskStatus,
)
from convert_tool.infrastructure.analysis.pdf_analysis import PyMuPdfDocumentAnalyzer
from convert_tool.infrastructure.converters.pdf import _pymupdf
from convert_tool.infrastructure.ocr.writer import PyMuPdfSearchableWriter
from convert_tool.infrastructure.persistence.janitor import StorageJanitor
from convert_tool.infrastructure.persistence.json_task_repository import (
    JsonFileTaskRepository,
)
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from convert_tool.interfaces.http.container import Container
from convert_tool.interfaces.http.routers import _ReleasingFileResponse, apply_operation
from tests.conftest import NOW, settings_for


def make_pdf(path: Path, text: str = "page") -> None:
    pymupdf = _pymupdf()
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 200), text)
    document.save(path)
    document.close()


def source_of(path: Path) -> SourceContent:
    return SourceContent(
        name=path.name,
        stream=io.BytesIO(path.read_bytes()),
        size=path.stat().st_size,
    )


class FakeOcrEngine:
    def __init__(self) -> None:
        self._status = OcrStatus(engine="fake", available=True)
        self._line = OcrLine("识别", (10.0, 10.0, 60.0, 20.0), 0.95)

    @property
    def status(self) -> OcrStatus:
        return self._status

    def recognize(self, source_path: Path) -> tuple[OcrPage, ...]:
        return (OcrPage(0, ("识别",), (self._line,)),)


class ReloadTrackingRepository:
    def __init__(self, inner: JsonFileTaskRepository, simulate_cancel: bool = False) -> None:
        self.inner = inner
        self.gets = 0
        self._simulate_cancel = simulate_cancel

    def add(self, task: ConversionTask) -> None:
        self.inner.add(task)

    def get(self, task_id: str) -> ConversionTask | None:
        self.gets += 1
        task = self.inner.get(task_id)
        if task is not None and self._simulate_cancel:
            task.cancel_requested = True
        return task

    def update(self, task: ConversionTask, expected_version=None) -> None:
        self.inner.update(task, expected_version=expected_version)

    def purge(self, task_ids) -> int:
        return self.inner.purge(task_ids)

    def list_all(self):
        return self.inner.list_all()


def build_pipeline(tmp_path: Path, repository):
    storage = LocalFileStorage(tmp_path / "blobs")
    use_case = OcrPipelineUseCase(
        storage,
        repository,
        PyMuPdfDocumentAnalyzer(storage),
        FakeOcrEngine(),
        PyMuPdfSearchableWriter(storage),
        lambda: NOW,
        lambda: "task-1",
    )
    return use_case, storage


def test_recovery_converges_stages_and_cancel_state(tmp_path):
    repository = JsonFileTaskRepository(tmp_path / "tasks.json")
    task = ConversionTask.create(
        "t1", Document("s", "a.txt", FileFormat("txt"), 1), FileFormat("pdf"), NOW
    )
    task.set_stages((("detect", "检测"), ("recognize", "识别")), NOW)
    task.start(NOW)
    task.begin_stage("detect", NOW)
    task.advance_stage("detect", 50, NOW)
    task.add_artifact(Document("a1", "page.txt", FileFormat("txt"), 5), NOW)
    task.request_cancel(NOW)
    repository.add(task)

    count = RecoverInterruptedTasksUseCase(repository, lambda: NOW).execute()
    loaded = repository.get("t1")

    assert count == 1
    assert loaded.status is TaskStatus.FAILED
    assert all(stage.status is StageStatus.FAILED for stage in loaded.stages)
    assert all("重启" in stage.message for stage in loaded.stages)
    assert loaded.current_stage is None
    assert loaded.cancel_requested is False
    assert len(loaded.artifacts) == 1


def test_pipeline_commits_against_latest_state(tmp_path):
    pdf = tmp_path / "a.pdf"
    make_pdf(pdf)
    repository = ReloadTrackingRepository(JsonFileTaskRepository(tmp_path / "tasks.json"))
    use_case, _ = build_pipeline(tmp_path, repository)

    task_id = use_case.create([source_of(pdf)], FileFormat("pdf"))
    use_case.execute(task_id)

    loaded = repository.inner.get(task_id)
    assert loaded.status is TaskStatus.COMPLETED
    assert loaded.cancel_requested is False
    assert repository.gets >= 5


def test_pipeline_stops_when_cancellation_appears_mid_run(tmp_path):
    pdf = tmp_path / "a.pdf"
    make_pdf(pdf)
    repository = ReloadTrackingRepository(
        JsonFileTaskRepository(tmp_path / "tasks.json"), simulate_cancel=True
    )
    use_case, _ = build_pipeline(tmp_path, repository)

    task_id = use_case.create([source_of(pdf)], FileFormat("pdf"))
    use_case.execute(task_id)

    loaded = repository.inner.get(task_id)
    assert loaded.status is TaskStatus.FAILED
    assert loaded.error_code == "task_cancelled"
    assert all(stage.status is StageStatus.FAILED for stage in loaded.stages)
    assert loaded.current_stage is None
    assert loaded.cancel_requested is False


def test_pipeline_discards_source_blob(tmp_path):
    pdf = tmp_path / "a.pdf"
    make_pdf(pdf)
    repository = JsonFileTaskRepository(tmp_path / "tasks.json")
    use_case, storage = build_pipeline(tmp_path, repository)

    task_id = use_case.create([source_of(pdf)], FileFormat("pdf"))
    source_document = repository.get(task_id).source
    use_case.execute(task_id)

    assert not storage.exists(source_document)
    assert storage.exists(repository.get(task_id).result)


def test_purge_stale_protects_active_blobs(tmp_path):
    storage = LocalFileStorage(tmp_path / "blobs")
    document = storage.store_upload("a.txt", io.BytesIO(b"x"))
    path = storage.path_of(document)
    stale = time.time() - 10_000
    os.utime(path, (stale, stale))

    assert storage.purge_stale(1.0, {document.file_id}) == 0
    assert path.exists()
    assert storage.purge_stale(1.0) == 1
    assert not path.exists()


class CountingStorage:
    def __init__(self) -> None:
        self.calls = 0

    def purge_stale(self, max_age_seconds, protected_ids=None) -> int:
        self.calls += 1
        return 0


def test_janitor_runs_periodically_and_stops():
    storage = CountingStorage()
    janitor = StorageJanitor(storage, 1.0, 0.01, lambda: set())

    janitor.start()
    deadline = time.monotonic() + 1.0
    while storage.calls < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    calls_before_stop = storage.calls
    janitor.stop()

    assert calls_before_stop >= 2
    assert janitor.running is False


def test_container_close_stops_janitor(tmp_path):
    container = Container(settings_for(tmp_path))
    container.start()
    try:
        assert container._janitor.running is True
    finally:
        container.close()
    assert container._janitor.running is False


def test_protected_blob_ids_cover_pending_tasks(tmp_path):
    container = Container(settings_for(tmp_path))
    try:
        task_ids = container.create_batch.execute(
            [SourceContent("a.txt", io.BytesIO(b"x"), 1)], FileFormat("docx")
        )
        source_id = container._tasks.get(task_ids[0]).source.file_id
        assert source_id in container._protected_blob_ids()
    finally:
        container.close()


def test_sync_result_is_released_after_response(tmp_path):
    first, second = tmp_path / "a.pdf", tmp_path / "b.pdf"
    make_pdf(first, "first")
    make_pdf(second, "second")
    container = Container(settings_for(tmp_path))
    try:
        uploads = [
            UploadFile(
                file=io.BytesIO(path.read_bytes()),
                filename=path.name,
                size=path.stat().st_size,
            )
            for path in (first, second)
        ]
        response = apply_operation(container, uploads, "manage_pages", {"action": "merge"})
        result_path = Path(response.path)
        assert isinstance(response, _ReleasingFileResponse)
        assert result_path.exists()

        # 响应发送完毕（或被客户端中断）后释放；不再依赖 FileResponse.background。
        asyncio.run(response(_HTTP_SCOPE, None, _AcceptingSend()))

        assert not result_path.exists()
    finally:
        container.close()


_HTTP_SCOPE = {
    "type": "http",
    "method": "GET",
    "path": "/api/tasks/x/result",
    "headers": [(b"host", b"127.0.0.1")],
    "asgi": {"spec_version": "2.4"},
}


class _AcceptingSend:
    async def __call__(self, message) -> None:
        return None
