from __future__ import annotations

import io
import json
import logging
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from convert_tool.application.use_cases.queries import (
    MAX_ARCHIVE_BYTES,
    MAX_ARCHIVE_TASKS,
    BuildResultArchiveUseCase,
    LocateResultUseCase,
)
from convert_tool.config.settings import Settings
from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import (
    DomainError,
    InvalidOperationInputError,
    InvalidTaskStateError,
    TaskNotFoundError,
)
from convert_tool.domain.value_objects import Document, FileFormat, TaskStatus
from convert_tool.infrastructure.observability import configure_logging
from convert_tool.infrastructure.persistence.in_memory_task_repository import (
    InMemoryTaskRepository,
)
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from convert_tool.interfaces.http.app import (
    _unexpected_error_handler,
    create_app,
    unexpected_error_response,
)
from convert_tool.interfaces.http.schemas import ArchiveRequest

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
OLD = NOW - timedelta(hours=100)


def completed_task(task_id="t1", now=NOW, size=10) -> ConversionTask:
    task = ConversionTask.create(
        task_id,
        Document("src", "a.txt", FileFormat("txt"), 1),
        FileFormat("pdf"),
        now,
    )
    task.start(now)
    task.complete(Document(task_id, "out.pdf", FileFormat("pdf"), size), now)
    return task


def fake_request():
    return SimpleNamespace(
        state=SimpleNamespace(request_id="rid"),
        url=SimpleNamespace(path="/api/tasks/archive"),
    )


class FakeArchiveWriter:
    def write(self, documents):
        return io.BytesIO(b"zip"), "files.zip"


def test_expired_is_a_terminal_status():
    assert TaskStatus.EXPIRED in TaskStatus.terminal()
    assert len(TaskStatus.terminal()) == 3


def test_expired_task_rejects_further_mutation():
    task = completed_task()
    assert task.expire_result(NOW) is True

    for action in (
        lambda: task.request_cancel(NOW),
        lambda: task.add_artifact(Document("a", "a.txt", FileFormat("txt"), 1), NOW),
        lambda: task.set_stages((("x", "y"),), NOW),
    ):
        with pytest.raises(InvalidTaskStateError):
            action()


def test_expired_result_keeps_original_updated_at():
    task = completed_task(now=OLD)
    original = task.updated_at
    version = task.version

    assert task.expire_result(NOW) is True
    assert task.updated_at == original
    assert task.version == version + 1
    assert OLD.timestamp() < NOW.timestamp()


def test_locate_result_reports_expired_state(tmp_path):
    storage = LocalFileStorage(tmp_path)
    tasks = InMemoryTaskRepository()
    task = completed_task()
    task.expire_result(NOW)
    tasks.add(task)

    with pytest.raises(TaskNotFoundError, match="过期"):
        LocateResultUseCase(tasks, storage).execute("t1")


def test_expired_task_is_excluded_from_archive():
    tasks = InMemoryTaskRepository()
    task = completed_task()
    task.expire_result(NOW)
    tasks.add(task)

    with pytest.raises(DomainError, match="没有可下载的结果"):
        BuildResultArchiveUseCase(tasks, FakeArchiveWriter()).execute(["t1"])


def test_archive_request_limits_task_count():
    with pytest.raises(ValidationError):
        ArchiveRequest(task_ids=[f"t{i}" for i in range(MAX_ARCHIVE_TASKS + 1)])
    assert ArchiveRequest(task_ids=["t1"]).task_ids == ["t1"]


def test_archive_use_case_limits_task_count():
    tasks = InMemoryTaskRepository()
    with pytest.raises(InvalidOperationInputError, match="最多打包"):
        BuildResultArchiveUseCase(tasks, FakeArchiveWriter()).execute(
            [f"t{i}" for i in range(MAX_ARCHIVE_TASKS + 1)]
        )


def test_archive_use_case_limits_total_bytes():
    tasks = InMemoryTaskRepository()
    tasks.add(completed_task(size=MAX_ARCHIVE_BYTES + 1))

    with pytest.raises(InvalidOperationInputError, match="总大小"):
        BuildResultArchiveUseCase(tasks, FakeArchiveWriter()).execute(["t1"])


def test_configure_logging_updates_level_on_repeat():
    project = logging.getLogger("convert_tool")
    try:
        configure_logging(logging.DEBUG)
        assert project.level == logging.DEBUG
        configure_logging(logging.WARNING)
        assert project.level == logging.WARNING
    finally:
        configure_logging(logging.INFO)


def test_both_500_exits_share_the_same_envelope():
    error = RuntimeError("内部路径 C:\\secret")
    first = unexpected_error_response(fake_request(), error)
    second = _unexpected_error_handler()(fake_request(), error)

    for response in (first, second):
        payload = json.loads(response.body)
        assert response.status_code == 500
        assert payload["error"]["code"] == "internal_error"
        assert b"secret" not in response.body

    with tempfile.TemporaryDirectory() as folder:
        app = create_app(
            Settings(Path(folder) / "s", Path(folder) / "w", open_browser=False)
        )
        try:
            assert Exception in app.exception_handlers
        finally:
            app.state.container.close()


def test_frontend_distinguishes_expired_and_purged_records():
    source = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert "expired: '结果已过期'" in source
    assert "'expired'].includes(task.status)" in source
    assert "task_purged" in source
    assert "任务记录已被清理" in source


def test_eval_baseline_uses_package_import():
    source = (ROOT / "tests" / "test_eval_baseline.py").read_text(encoding="utf-8")
    assert "sys.path.insert" not in source
    assert "from tests.fixtures.eval_samples import" in source
    assert "cell_accuracy" in source
    assert "value_precision" in source
