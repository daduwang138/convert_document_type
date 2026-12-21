from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
from threading import Thread

from starlette.requests import Request
from starlette.responses import Response

from convert_tool.application.dto import TaskSnapshot
from convert_tool.application.use_cases.recovery import RecoverInterruptedTasksUseCase
from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import (
    ConversionError,
    DomainError,
    OcrUnavailableError,
    StorageError,
    TaskNotFoundError,
    UnsupportedFormatError,
)
from convert_tool.domain.value_objects import (
    Document,
    FileFormat,
    StageStatus,
    TaskStatus,
)
from convert_tool.infrastructure.concurrency import SingleInstanceGuard
from convert_tool.infrastructure.observability import (
    REQUEST_ID,
    JsonLogFormatter,
    current_request_id,
)
from convert_tool.infrastructure.persistence.json_task_repository import (
    JsonFileTaskRepository,
)
from convert_tool.interfaces.http.app import (
    begin_request,
    create_app,
    finish_request,
)
from convert_tool.interfaces.http.routers import health
from tests.conftest import NOW, ROOT, settings_for


def scope(headers=None) -> dict:
    return {
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/api/health",
        "raw_path": b"/api/health",
        "query_string": b"",
        "headers": headers or [],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }


def new_task(task_id: str = "t1") -> ConversionTask:
    return ConversionTask.create(
        task_id,
        Document("src", "a.txt", FileFormat("txt"), 1),
        FileFormat("pdf"),
        NOW,
    )


def _all_domain_errors() -> set[type[DomainError]]:
    found: set[type[DomainError]] = {DomainError}
    pending = [DomainError]
    while pending:
        parent = pending.pop()
        for child in parent.__subclasses__():
            if child not in found:
                found.add(child)
                pending.append(child)
    return found


def test_domain_errors_have_unique_codes_and_valid_categories():
    types = _all_domain_errors()
    codes = [error_type.code for error_type in types]
    assert len(codes) == len(set(codes))
    for error_type in types:
        assert error_type.category in ("client", "server")
        if error_type.category == "server":
            assert error_type.status_code == 500


def test_error_classification_matches_legacy_status_codes():
    assert StorageError.category == "server"
    assert ConversionError.category == "server"
    assert StorageError.status_code == 500
    assert TaskNotFoundError.status_code == 404
    assert UnsupportedFormatError.status_code == 400
    assert OcrUnavailableError.status_code == 400


def test_error_describe_carries_context():
    error = StorageError("保存失败", path="blobs/a.bin")
    assert error.describe() == {
        "code": "storage_failed",
        "category": "server",
        "status_code": 500,
        "context": {"path": "blobs/a.bin"},
    }


def test_app_registers_single_base_domain_error_handler(tmp_path):
    app = create_app(settings_for(tmp_path))
    try:
        assert DomainError in app.exception_handlers
        domain_handlers = [
            key
            for key in app.exception_handlers
            if isinstance(key, type) and issubclass(key, DomainError)
        ]
        assert domain_handlers == [DomainError]
    finally:
        app.state.container.close()


def test_new_domain_error_subclass_reuses_base_handler(tmp_path):
    class FutureCapabilityError(DomainError):
        code = "future_capability_error"

    app = create_app(settings_for(tmp_path))
    try:
        assert FutureCapabilityError not in app.exception_handlers
        assert DomainError in app.exception_handlers
        response = app.exception_handlers[DomainError](
            Request(scope()), FutureCapabilityError("尚未支持")
        )
        assert response.status_code == 400
        assert json.loads(response.body)["error"]["code"] == "future_capability_error"
    finally:
        app.state.container.close()


def test_client_error_response_contains_code_and_request_id(tmp_path):
    app = create_app(settings_for(tmp_path))
    try:
        response = app.exception_handlers[DomainError](
            Request(scope()), UnsupportedFormatError("格式错误")
        )
    finally:
        app.state.container.close()

    payload = json.loads(response.body)
    assert response.status_code == 400
    assert payload["detail"] == "格式错误"
    assert payload["error"]["code"] == "unsupported_format"
    assert payload["error"]["category"] == "client"
    assert payload["error"]["request_id"]
    assert response.headers["x-request-id"] == payload["error"]["request_id"]


def test_server_error_response_is_sanitized_with_code(tmp_path):
    app = create_app(settings_for(tmp_path))
    try:
        response = app.exception_handlers[DomainError](
            Request(scope()), StorageError("保存失败 C:\\Users\\secret\\blobs\\a.txt")
        )
    finally:
        app.state.container.close()

    payload = json.loads(response.body)
    assert response.status_code == 500
    assert b"secret" not in response.body
    assert "内部错误" in payload["detail"]
    assert payload["error"]["code"] == "storage_failed"
    assert payload["error"]["category"] == "server"


def test_request_context_reuses_incoming_request_id():
    request = Request(scope(headers=[(b"x-request-id", b"given-id")]))
    token, request_id, started = begin_request(request)
    try:
        assert request_id == "given-id"
        assert current_request_id() == "given-id"
        response = Response("ok")
        finish_request(request, response, request_id, started)
        assert response.headers["x-request-id"] == "given-id"
    finally:
        REQUEST_ID.reset(token)


def test_request_context_rejects_untrusted_request_id():
    for bad in (b"x" * 200, b"bad id", b"bad/slash", b"\xe4\xb8\xad\xe6\x96\x87"):
        request = Request(scope(headers=[(b"x-request-id", bad)]))
        token, request_id, started = begin_request(request)
        try:
            assert request_id != bad.decode("latin-1")
            assert len(request_id) == 16
            response = Response("ok")
            finish_request(request, response, request_id, started)
            assert response.headers["x-request-id"] == request_id
        finally:
            REQUEST_ID.reset(token)


def test_request_context_generates_request_id_when_missing():
    request = Request(scope())
    token, request_id, started = begin_request(request)
    try:
        assert len(request_id) == 16
        assert current_request_id() == request_id
        response = Response("ok")
        finish_request(request, response, request_id, started)
        assert response.headers["x-request-id"] == request_id
    finally:
        REQUEST_ID.reset(token)


def test_json_log_formatter_emits_parseable_payload():
    record = logging.LogRecord(
        "convert_tool.test", logging.INFO, __file__, 1, "processed %s", ("item",), None
    )
    token = REQUEST_ID.set("rid-123")
    try:
        payload = json.loads(JsonLogFormatter().format(record))
    finally:
        REQUEST_ID.reset(token)

    assert payload["message"] == "processed item"
    assert payload["request_id"] == "rid-123"
    assert payload["level"] == "INFO"


def test_task_failure_records_stable_error_code():
    task = new_task()
    task.start(NOW)
    task.fail_with(StorageError("磁盘已满"), NOW)

    assert task.error_code == "storage_failed"
    assert "磁盘已满" in task.error
    snapshot = TaskSnapshot.from_task(task)
    assert snapshot.error_code == "storage_failed"


def test_non_domain_failure_uses_exception_class_name():
    task = new_task()
    task.start(NOW)
    task.fail_with(RuntimeError("boom"), NOW)
    assert task.error_code == "RuntimeError"


def test_interrupted_task_records_code():
    task = new_task()
    task.set_stages((("detect", "检测"), ("recognize", "识别")), NOW)
    task.interrupt("服务重启导致任务中断，请重新提交", NOW)
    assert task.error_code == "task_interrupted"
    assert all(stage.status is StageStatus.FAILED for stage in task.stages)


def test_error_code_survives_persistence_roundtrip(tmp_path):
    repository = JsonFileTaskRepository(tmp_path / "tasks.json")
    task = new_task()
    task.start(NOW)
    task.fail_with(ConversionError("转换失败"), NOW)
    repository.add(task)

    loaded = repository.get("t1")
    assert loaded.error_code == "conversion_failed"
    assert loaded.status is TaskStatus.FAILED


def test_restart_recovery_converges_stages_and_error_code(tmp_path):
    repository = JsonFileTaskRepository(tmp_path / "tasks.json")
    task = new_task()
    task.set_stages((("detect", "检测"), ("recognize", "识别")), NOW)
    task.start(NOW)
    task.begin_stage("detect", NOW)
    task.advance_stage("detect", 50, NOW)
    repository.add(task)

    RecoverInterruptedTasksUseCase(repository, lambda: NOW).execute()
    loaded = repository.get("t1")

    assert loaded.error_code == "task_interrupted"
    assert loaded.current_stage is None
    assert all(stage.status is StageStatus.FAILED for stage in loaded.stages)


def test_health_endpoint_reports_task_counts(tmp_path):
    app = create_app(settings_for(tmp_path))
    try:
        container = app.state.container
        pending_task = new_task("pending-1")
        running_task = new_task("running-1")
        running_task.start(NOW)
        container._tasks.add(pending_task)
        container._tasks.add(running_task)

        response = health(container)

        assert response.status == "ok"
        assert response.tasks == 2
        assert response.pending == 1
        assert response.running == 1
    finally:
        app.state.container.close()


def test_frontend_displays_task_error_code():
    # 错误文案已收进共享内核，两端渲染同一份视图模型。
    content = (ROOT / "web" / "core.js").read_text(encoding="utf-8")
    assert "task.error_code" in content


def test_repository_handles_concurrent_writes(tmp_path):
    path = tmp_path / "tasks.json"
    repository = JsonFileTaskRepository(path)

    def worker(index: int) -> None:
        repository.add(new_task(f"t{index}"))

    threads = [Thread(target=worker, args=(index,)) for index in range(24)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert len(repository.list_all()) == 24
    persisted = json.loads(path.read_text(encoding="utf-8"))
    assert len(persisted) == 24
    assert not (tmp_path / "tasks.json.tmp").exists()


def test_instance_lock_is_enforced_across_processes(tmp_path):
    lock_path = tmp_path / "instance.lock"
    guard = SingleInstanceGuard(lock_path)
    guard.acquire()
    script = (
        "from pathlib import Path\n"
        "from convert_tool.infrastructure.concurrency import SingleInstanceGuard\n"
        f"SingleInstanceGuard(Path({str(lock_path)!r})).acquire()\n"
        "print('ACQUIRED')\n"
    )
    try:
        completed = subprocess.run(
            [sys.executable, "-c", script],
            cwd=ROOT,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
    finally:
        guard.release()

    assert completed.returncode != 0
    assert "ACQUIRED" not in completed.stdout
