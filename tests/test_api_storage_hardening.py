from __future__ import annotations

import io
import os
import time
import zipfile
from pathlib import Path

import pytest
from fastapi import BackgroundTasks, UploadFile
from starlette.requests import Request

import convert_tool.infrastructure.converters.factory as factory
from convert_tool.application.use_cases.queries import (
    BuildResultArchiveUseCase,
    LocateResultUseCase,
)
from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import (
    DomainError,
    StorageError,
    TaskNotFoundError,
    UploadLimitError,
)
from convert_tool.domain.value_objects import (
    ConversionKey,
    Document,
    FileFormat,
)
from convert_tool.infrastructure.archiving import ZipArchiveWriter
from convert_tool.infrastructure.external.libreoffice import LibreOfficeRunner
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from convert_tool.interfaces.http.app import create_app
from convert_tool.interfaces.http.container import Container
from convert_tool.interfaces.http.routers import _stream_chunks, schedule_conversions
from tests.conftest import NOW, settings_for
from tests.fixtures.in_memory_task_repository import (
    InMemoryTaskRepository,
)

from .conftest import FakeStorage


def completed_task(task_id: str, result_id: str) -> ConversionTask:
    task = ConversionTask.create(
        task_id,
        Document("src", "a.txt", FileFormat("txt"), 1),
        FileFormat("docx"),
        NOW,
    )
    task.start(NOW)
    task.complete(Document(result_id, "a.docx", FileFormat("docx"), 8), NOW)
    return task


def test_batch_total_size_is_limited(tmp_path):
    container = Container(settings_for(tmp_path, max_batch_mb=0))
    upload = UploadFile(file=io.BytesIO(b"data"), filename="a.txt", size=4)

    with pytest.raises(UploadLimitError) as raised:
        schedule_conversions(BackgroundTasks(), container, [upload], "docx")

    assert raised.value.status_code == 413
    assert "上传总量" in raised.value.message


def test_purge_stale_removes_only_expired_blobs(tmp_path):
    storage = LocalFileStorage(tmp_path / "storage")
    fresh = tmp_path / "storage" / "blobs" / "fresh.pdf"
    stale = tmp_path / "storage" / "blobs" / "stale.pdf"
    fresh.write_bytes(b"new")
    stale.write_bytes(b"old")
    expired = time.time() - 7200
    os.utime(stale, (expired, expired))

    assert storage.purge_stale(3600) == 1
    assert fresh.exists()
    assert not stale.exists()


def test_locate_result_rejects_missing_file(tmp_path):
    storage = LocalFileStorage(tmp_path / "storage")
    tasks = InMemoryTaskRepository()
    tasks.add(completed_task("t1", "t1"))

    with pytest.raises(TaskNotFoundError, match="结果文件已失效"):
        LocateResultUseCase(tasks, storage).execute("t1")


def test_server_errors_do_not_leak_local_paths(tmp_path):
    app = create_app(settings_for(tmp_path))
    scope = {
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
    handler = app.exception_handlers[DomainError]
    response = handler(
        Request(scope),
        StorageError("保存失败: C:\\Users\\secret\\blobs\\a.txt"),
    )

    assert response.status_code == 500
    assert b"secret" not in response.body
    assert "内部错误" in response.body.decode("utf-8")


def test_archive_returns_readable_stream():
    storage, tasks = FakeStorage(), InMemoryTaskRepository()
    storage.blobs["r1"] = b"payload"
    tasks.add(completed_task("t1", "r1"))

    stream, filename = BuildResultArchiveUseCase(tasks, ZipArchiveWriter(storage)).execute(["t1"])

    assert filename.endswith(".zip")
    with zipfile.ZipFile(stream) as archive:
        assert archive.read("a.docx") == b"payload"
    stream.close()


def test_stream_chunks_closes_stream():
    stream = io.BytesIO(b"abcdef")
    assert b"".join(_stream_chunks(stream)) == b"abcdef"
    assert stream.closed


def test_invalid_libreoffice_path_is_reported(tmp_path):
    invalid = str(tmp_path / "missing" / "soffice.exe")
    runner = LibreOfficeRunner(configured_path=invalid)
    assert runner.configured_invalid is True

    registry = factory.build_converter_registry(libreoffice_path=invalid)
    capability = registry.find(ConversionKey(FileFormat("doc"), FileFormat("pdf")))
    assert capability is not None
    if capability.available:
        # 本机装了 WPS / Microsoft Office：LibreOffice 路径无效但 COM 兜底可用，
        # 此时不应把能力标成不可用，提示里要说明导出由 WPS / Office 完成。
        assert "Office" in capability.hint
    else:
        assert "配置" in capability.reason


def test_frontend_guards_against_known_regressions():
    script = Path(__file__).resolve().parents[1] / "web" / "app.js"
    content = script.read_text(encoding="utf-8")

    assert "setInterval" not in content
    # 轮询间隔常量在共享内核，app.js 只引用，不写死字面量。
    assert "setTimeout(poll, POLL_INTERVAL)" in content
    assert "POLL_INTERVAL = 800" in (script.parent / "core.js").read_text(encoding="utf-8")
    assert "setTimeout(() => URL.revokeObjectURL(url)" in content
    assert "capabilitiesLoaded" in content
    assert "const snapshot = [...state.files]" in content
    assert "all.every(isTerminal)" in content
    assert "任务记录已被清理" in content
