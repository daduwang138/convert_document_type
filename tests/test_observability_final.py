from __future__ import annotations

import io
import json
import logging
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse

from convert_tool.domain.exceptions import UnsupportedOperationError
from convert_tool.domain.value_objects import (
    BlobRef,
    Document,
    FileFormat,
    OcrStatus,
    OperationType,
)
from convert_tool.infrastructure import probers
from convert_tool.infrastructure.external.libreoffice import LibreOfficeRunner
from convert_tool.infrastructure.observability import (
    CurrentStderrHandler,
    JsonLogFormatter,
    configure_logging,
)
from convert_tool.infrastructure.ocr.runtime import RuntimeOcrEngine
from convert_tool.infrastructure.operations.factory import build_operation_registry
from convert_tool.interfaces.http import app as app_module
from convert_tool.interfaces.http.routers import _stream_chunks, download_archive
from convert_tool.interfaces.http.schemas import ArchiveRequest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _configured_logging():
    """本文件的断言依赖 INFO 级别日志，独立运行本文件时也需同样的前提。"""
    configure_logging()


def scope() -> dict:
    return {
        "type": "http",
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/api/tasks/archive",
        "raw_path": b"/api/tasks/archive",
        "query_string": b"",
        "headers": [],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
    }


class CaptureHandler(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


def capture_logs():
    logger = logging.getLogger("convert_tool.interfaces.http.app")
    capture = CaptureHandler()
    logger.addHandler(capture)
    return logger, capture


class StubOcrEngine:
    def __init__(self, available: bool = True) -> None:
        self._status = OcrStatus("stub", available)
        self.calls = 0

    @property
    def status(self) -> OcrStatus:
        return self._status

    def recognize(self, document: Document):
        self.calls += 1
        return ()


def test_unexpected_error_response_is_sanitized_and_logs_extra():
    logger, capture = capture_logs()
    try:
        response = app_module.unexpected_error_response(
            Request(scope()), RuntimeError("C:\\Users\\secret\\boom")
        )
    finally:
        logger.removeHandler(capture)

    payload = json.loads(response.body)
    assert response.status_code == 500
    assert b"secret" not in response.body
    assert payload["error"]["code"] == "internal_error"
    assert payload["error"]["request_id"]
    assert capture.records
    record = capture.records[-1]
    assert record.code == "internal_error"
    assert record.request_id == payload["error"]["request_id"]
    assert record.path == "/api/tasks/archive"
    assert "RuntimeError" in record.error_detail


def test_finish_request_emits_structured_fields():
    logger, capture = capture_logs()
    try:
        app_module.finish_request(
            Request(scope()), Response("ok"), "rid-fixed", time.perf_counter()
        )
    finally:
        logger.removeHandler(capture)

    record = capture.records[-1]
    assert record.method == "GET"
    assert record.path == "/api/tasks/archive"
    assert record.status == 200
    assert isinstance(record.duration_ms, float)
    assert record.request_id == "rid-fixed"


def test_json_formatter_serializes_extra_fields():
    record = logging.LogRecord("convert_tool.test", logging.INFO, __file__, 1, "probe", (), None)
    record.code = "sample_code"
    record.status = 200
    record.method = "GET"
    record.path = "/api/health"
    record.duration_ms = 1.5
    payload = json.loads(JsonLogFormatter().format(record))

    assert payload["code"] == "sample_code"
    assert payload["status"] == 200
    assert payload["duration_ms"] == 1.5


def test_configure_logging_is_idempotent_and_reaches_current_stderr():
    configure_logging()
    project = logging.getLogger("convert_tool")
    count = len(project.handlers)
    configure_logging()
    assert len(project.handlers) == count
    assert any(isinstance(handler, CurrentStderrHandler) for handler in project.handlers)
    source = (ROOT / "convert_tool" / "interfaces" / "http" / "app.py").read_text(encoding="utf-8")
    assert "configure_logging()" in source


def test_middleware_handles_exception_without_reraise():
    source = (ROOT / "convert_tool" / "interfaces" / "http" / "app.py").read_text(encoding="utf-8")
    middleware = source[source.index("async def observability_middleware") :]
    middleware = middleware[: middleware.index("def create_app")]
    assert "unexpected_error_response(request, error)" in middleware
    assert "finish_request(request, response" in middleware
    assert "        raise\n" not in middleware


def test_archive_response_streams_and_closes_stream():
    stream = io.BytesIO(b"PK\x03\x04archive-payload")
    container = SimpleNamespace(
        build_archive=SimpleNamespace(execute=lambda ids: (stream, "files.zip"))
    )

    response = download_archive(ArchiveRequest(task_ids=["t1"]), container)

    assert isinstance(response, StreamingResponse)
    assert response.media_type == "application/zip"
    assert "files.zip" in response.headers["content-disposition"]
    payload = b"".join(_stream_chunks(stream))
    assert payload == b"PK\x03\x04archive-payload"
    assert stream.closed


def test_libreoffice_prober_shares_runner_instance(tmp_path):
    missing = tmp_path / "missing" / "soffice.exe"
    runner = LibreOfficeRunner(str(missing))
    prober = probers.libreoffice_probe(runner, ttl_seconds=60.0)

    ready, reason = prober()
    assert ready is False
    assert "配置" in reason
    assert runner.configured_invalid is True

    executable = tmp_path / "soffice.exe"
    executable.write_bytes(b"exe")
    runner.executable = None
    runner._configured_path = str(executable)
    ready, reason = prober.refresh()
    assert ready is True
    assert reason == ""
    assert runner.executable == str(executable)
    assert runner.configured_invalid is False


def test_operation_run_rechecks_availability(monkeypatch):
    registry = build_operation_registry()
    original = probers.module_available
    monkeypatch.setattr(
        probers, "module_available", lambda name: False if name == "PIL" else original(name)
    )
    registry.refresh()

    with pytest.raises(UnsupportedOperationError, match="Pillow"):
        registry.run(OperationType.IMAGES_TO_PDF, [], BlobRef("out.pdf"))


def test_runtime_engine_snapshot_is_stable_within_ttl():
    engines = [StubOcrEngine(), StubOcrEngine()]
    index = {"value": 0}

    def factory():
        engine = engines[min(index["value"], len(engines) - 1)]
        index["value"] += 1
        return engine

    runtime = RuntimeOcrEngine(factory, ttl_seconds=60.0)
    first = runtime.snapshot()
    assert runtime.snapshot() is first
    runtime.refresh()
    assert runtime.snapshot() is not first


def test_ocr_kernel_uses_bound_engine(tmp_path):
    from convert_tool.application.use_cases.ocr_kernel import OcrRecognitionKernel
    from convert_tool.infrastructure.ocr.writer import PyMuPdfSearchableWriter
    from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage

    storage = LocalFileStorage(tmp_path)
    bound = StubOcrEngine()
    kernel = OcrRecognitionKernel(
        SimpleNamespace(analyze=lambda document: SimpleNamespace(page_count=1)),
        StubOcrEngine(),
        PyMuPdfSearchableWriter(storage),
    )

    outcome = kernel.run(
        Document("src", "a.pdf", FileFormat("pdf"), 1),
        BlobRef("out.txt"),
        FileFormat("txt"),
        engine=bound,
    )

    assert bound.calls == 1
    assert outcome.pages == ()


def test_frontend_polling_hardening():
    source = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    for needle in (
        "pollGeneration",
        "pendingIds",
        "generation !== state.pollGeneration",
        "all.every(isTerminal)",
        "setTimeout(poll, 800)",
    ):
        assert needle in source
    marker = "state.pollFailures >= MAX_POLL_FAILURES"
    branch = source[source.index(marker) : source.index(marker) + 320]
    assert "stopPolling()" in branch
