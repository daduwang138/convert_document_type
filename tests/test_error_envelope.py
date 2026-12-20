from __future__ import annotations

import io
import json

import pytest
from fastapi import BackgroundTasks, UploadFile
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import Request

from convert_tool.config.settings import Settings
from convert_tool.domain.exceptions import (
    DomainError,
    StorageError,
    UnsupportedFormatError,
    UploadLimitError,
)
from convert_tool.infrastructure.concurrency import InstanceAlreadyRunningError
from convert_tool.interfaces.http.app import (
    _domain_error_handler,
    _http_error_handler,
    _unexpected_error_handler,
    _validation_error_handler,
    create_app,
)
from convert_tool.interfaces.http.container import Container
from convert_tool.interfaces.http.routers import schedule_conversions
from tests.conftest import ROOT, settings_for


def scope() -> dict:
    return {
        "type": "http",
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/conversions",
        "raw_path": b"/api/conversions",
        "query_string": b"",
        "headers": [],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }


def payload_of(response) -> dict:
    return json.loads(response.body)


def test_http_exception_uses_unified_envelope():
    response = _http_error_handler()(
        Request(scope()),
        StarletteHTTPException(status_code=413, detail="文件过大"),
    )
    payload = payload_of(response)

    assert response.status_code == 413
    assert payload["detail"] == "文件过大"
    assert payload["error"]["code"] == "http_413"
    assert payload["error"]["category"] == "client"
    assert payload["error"]["request_id"]
    assert response.headers["x-request-id"] == payload["error"]["request_id"]


def test_http_5xx_is_sanitized():
    response = _http_error_handler()(
        Request(scope()),
        StarletteHTTPException(status_code=500, detail="C:\\Users\\secret\\a.txt"),
    )
    payload = payload_of(response)

    assert response.status_code == 500
    assert b"secret" not in response.body
    assert payload["error"]["code"] == "http_500"
    assert payload["error"]["category"] == "server"
    assert "内部错误" in payload["detail"]


def test_validation_error_reports_fields_without_leaking_values():
    error = RequestValidationError(
        [
            {
                "loc": ("body", "task_ids"),
                "msg": "field required",
                "type": "value_error.missing",
            }
        ]
    )
    response = _validation_error_handler()(Request(scope()), error)
    payload = payload_of(response)

    assert response.status_code == 422
    assert payload["error"]["code"] == "validation_error"
    assert payload["error"]["category"] == "client"
    assert payload["error"]["context"]["fields"] == ["body.task_ids"]
    assert "校验失败" in payload["detail"]
    assert "request_id" in payload["error"]


def test_unexpected_exception_uses_catch_all_envelope():
    response = _unexpected_error_handler()(
        Request(scope()), RuntimeError("C:\\Users\\secret\\boom")
    )
    payload = payload_of(response)

    assert response.status_code == 500
    assert b"secret" not in response.body
    assert payload["error"]["code"] == "internal_error"
    assert payload["error"]["category"] == "server"
    assert "内部错误" in payload["detail"]


def test_server_domain_error_does_not_expose_internal_context(tmp_path):
    app = create_app(settings_for(tmp_path))
    try:
        response = app.exception_handlers[DomainError](
            Request(scope()),
            StorageError("保存失败", path="C:\\Users\\secret\\blobs\\a.txt"),
        )
    finally:
        app.state.container.close()

    payload = payload_of(response)
    assert b"secret" not in response.body
    assert "context" not in payload["error"]


def test_client_domain_error_exposes_context(tmp_path):
    app = create_app(settings_for(tmp_path))
    try:
        response = app.exception_handlers[DomainError](
            Request(scope()), UnsupportedFormatError("格式错误", extension="xyz")
        )
    finally:
        app.state.container.close()

    payload = payload_of(response)
    assert payload["error"]["context"] == {"extension": "xyz"}


def test_all_failure_paths_share_the_same_request_id():
    request = Request(scope())
    request.state.request_id = "rid-fixed"
    responses = [
        _http_error_handler()(request, StarletteHTTPException(413, "文件过大")),
        _validation_error_handler()(request, RequestValidationError([])),
        _unexpected_error_handler()(request, RuntimeError("boom")),
    ]

    for response in responses:
        payload = payload_of(response)
        assert payload["error"]["request_id"] == "rid-fixed"
        assert response.headers["x-request-id"] == "rid-fixed"


def test_upload_limit_routes_through_http_envelope(tmp_path):
    container = Container(settings_for(tmp_path, max_upload_mb=0))
    try:
        upload = UploadFile(file=io.BytesIO(b"data"), filename="a.txt", size=4)
        with pytest.raises(UploadLimitError) as raised:
            schedule_conversions(BackgroundTasks(), container, [upload], "docx")
        response = _domain_error_handler()(Request(scope()), raised.value)
        assert response.status_code == 413
        assert payload_of(response)["error"]["code"] == "upload_too_large"
    finally:
        container.close()


def test_app_registers_all_four_envelope_handlers(tmp_path):
    app = create_app(settings_for(tmp_path))
    try:
        handlers = app.exception_handlers
        assert StarletteHTTPException in handlers
        assert RequestValidationError in handlers
        assert Exception in handlers
        assert handlers[StarletteHTTPException] is not handlers[RequestValidationError]
        assert DomainError in handlers
    finally:
        app.state.container.close()


def test_startup_failure_has_stable_code():
    source = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "instance_already_running" in source
    assert "startup_failed" in source


def test_startup_failure_exits_nonzero(monkeypatch):
    import main as entry

    settings = Settings(ROOT / "storage", ROOT / "web", open_browser=False)
    monkeypatch.setattr(entry.Settings, "from_env", staticmethod(lambda: settings))

    def fail_create_app(_settings):
        raise InstanceAlreadyRunningError("already running")

    monkeypatch.setattr(entry, "create_app", fail_create_app)

    with pytest.raises(SystemExit) as raised:
        entry.main()
    assert raised.value.code == 1


def test_frontend_attaches_error_code_to_messages():
    source = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    core = (ROOT / "web" / "core.js").read_text(encoding="utf-8")
    # errorMessage 的定义在共享内核，app.js 只负责调用。
    assert "function errorMessage" in core
    assert "payload.error.code" in core
    assert "errorMessage(" in source
    assert source.count("errorMessage(") >= 4
