from __future__ import annotations

import io
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from convert_tool.application.dto import SourceContent
from convert_tool.application.upload import store_uploads
from convert_tool.application.use_cases.queries import QueryTasksUseCase
from convert_tool.application.use_cases.resume import ResumeTaskUseCase
from convert_tool.config.settings import Settings
from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import (
    DomainError,
    InvalidTaskStateError,
    TaskNotFoundError,
)
from convert_tool.domain.value_objects import (
    Document,
    FileFormat,
    StageStatus,
    TaskStatus,
)
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from convert_tool.interfaces.http.app import create_app
from convert_tool.interfaces.http.routers import resume_task
from tests.fixtures.in_memory_task_repository import (
    InMemoryTaskRepository,
)

NOW = datetime(2026, 1, 1, tzinfo=UTC)
ROOT = Path(__file__).resolve().parents[1]


def failed_task(source: Document, task_id: str = "t1") -> ConversionTask:
    task = ConversionTask.create(task_id, source, FileFormat("txt"), NOW)
    task.start(NOW)
    task.set_stages((("detect", "检测"), ("write", "写出")), NOW)
    task.add_artifact(Document("art", "a.txt", FileFormat("txt"), 1), NOW)
    task.fail("服务重启", NOW, code="task_interrupted")
    return task


def store_pdf(tmp_path: Path) -> tuple[LocalFileStorage, Document]:
    import pymupdf

    source = tmp_path / "input.pdf"
    document = pymupdf.open()
    document.new_page()
    document.save(source)
    document.close()
    payload = source.read_bytes()
    storage = LocalFileStorage(tmp_path)
    stored = store_uploads(
        storage, [SourceContent("input.pdf", io.BytesIO(payload), len(payload))]
    )[0]
    return storage, stored


def test_requeue_resets_failed_task_to_pending():
    task = failed_task(Document("src", "a.txt", FileFormat("txt"), 1))
    version = task.version

    task.requeue(NOW)

    assert task.status is TaskStatus.PENDING
    assert task.progress == 0
    assert task.result is None
    assert task.error is None
    assert task.error_code is None
    assert task.cancel_requested is False
    assert task.current_stage is None
    assert task.artifacts == ()
    assert all(stage.status is StageStatus.PENDING for stage in task.stages)
    assert task.version == version + 1


def test_requeue_rejects_non_failed_states():
    source = Document("src", "a.txt", FileFormat("txt"), 1)
    pending = ConversionTask.create("t1", source, FileFormat("txt"), NOW)
    with pytest.raises(InvalidTaskStateError):
        pending.requeue(NOW)

    running = ConversionTask.create("t2", source, FileFormat("txt"), NOW)
    running.start(NOW)
    with pytest.raises(InvalidTaskStateError):
        running.requeue(NOW)


def test_resume_use_case_requeues_existing_task(tmp_path):
    storage, stored = store_pdf(tmp_path)
    tasks = InMemoryTaskRepository()
    tasks.add(failed_task(stored))

    snapshot = ResumeTaskUseCase(tasks, storage, lambda: NOW).execute("t1")

    assert snapshot.status == "pending"
    assert snapshot.error_code is None
    assert tasks.get("t1").status is TaskStatus.PENDING


def test_resume_rejects_missing_input_blob(tmp_path):
    storage = LocalFileStorage(tmp_path)
    tasks = InMemoryTaskRepository()
    missing = Document("missing", "gone.pdf", FileFormat("pdf"), 1)
    tasks.add(failed_task(missing))

    with pytest.raises(DomainError, match="已过期"):
        ResumeTaskUseCase(tasks, storage, lambda: NOW).execute("t1")


def test_resume_rejects_unknown_and_active_tasks(tmp_path):
    storage, stored = store_pdf(tmp_path)
    tasks = InMemoryTaskRepository()
    use_case = ResumeTaskUseCase(tasks, storage, lambda: NOW)

    with pytest.raises(TaskNotFoundError):
        use_case.execute("missing")

    tasks.add(ConversionTask.create("t2", stored, FileFormat("txt"), NOW))
    with pytest.raises(InvalidTaskStateError):
        use_case.execute("t2")


def test_query_tasks_marks_resumable_only_when_input_exists(tmp_path):
    storage, stored = store_pdf(tmp_path)
    tasks = InMemoryTaskRepository()
    tasks.add(failed_task(stored, "resumable"))
    tasks.add(failed_task(Document("gone", "gone.pdf", FileFormat("pdf"), 1), "expired"))

    snapshots = {item.id: item.resumable for item in QueryTasksUseCase(tasks, storage).execute()}

    assert snapshots == {"resumable": True, "expired": False}


def test_query_tasks_without_storage_never_marks_resumable():
    tasks = InMemoryTaskRepository()
    tasks.add(failed_task(Document("src", "a.txt", FileFormat("txt"), 1)))

    (snapshot,) = QueryTasksUseCase(tasks).execute()

    assert snapshot.resumable is False


class RecordingBatch:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def execute_batch(self, task_ids):
        self.calls.append(tuple(task_ids))


class BackgroundTasksStub:
    def __init__(self) -> None:
        self.tasks: list[tuple] = []

    def add_task(self, func, *args, **kwargs) -> None:
        self.tasks.append((func, args, kwargs))


def test_resume_route_requeues_and_schedules_execution(tmp_path):
    storage, stored = store_pdf(tmp_path)
    tasks = InMemoryTaskRepository()
    tasks.add(failed_task(stored))
    batch = RecordingBatch()
    deferred = []
    executor = SimpleNamespace(deferred=lambda work: deferred.append(work) or work)
    view = SimpleNamespace(
        resume_task=ResumeTaskUseCase(tasks, storage, lambda: NOW),
        run_batch=batch,
        executor=executor,
    )
    background = BackgroundTasksStub()

    response = resume_task("t1", background, view)

    assert response.status == "pending"
    assert len(background.tasks) == 1
    assert len(deferred) == 1  # 续传任务必须经 GatedTaskExecutor 登记
    func, args, _ = background.tasks[0]
    func(*args)
    assert batch.calls == [("t1",)]


def test_openapi_exposes_resume_endpoint():
    with tempfile.TemporaryDirectory() as folder:
        app = create_app(Settings(Path(folder) / "s", Path(folder) / "w", open_browser=False))
        try:
            assert "/api/tasks/{task_id}/resume" in app.openapi()["paths"]
        finally:
            app.state.container.close()


def test_frontend_resume_entry_is_wired():
    source = (ROOT / "web" / "app.js").read_text(encoding="utf-8")

    assert "if (task.resumable)" in source
    assert "resume.onclick = () => resumeTask(task.id)" in source
    assert "apiFetch(`/api/tasks/${id}/resume`" in source
    assert "async function resumeTask(id)" in source
