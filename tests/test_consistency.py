from __future__ import annotations

import io
import sys
import types
from pathlib import Path

import pytest
from fastapi import BackgroundTasks, HTTPException, UploadFile
from starlette.requests import Request

import convert_tool.infrastructure.converters.pdf as pdf_module
from convert_tool.config.settings import Settings
from convert_tool.domain.exceptions import (
    ConversionError,
    DomainError,
    StorageError,
    TaskNotFoundError,
    UnsupportedConversionError,
    UnsupportedFormatError,
)
from convert_tool.domain.value_objects import ConversionKey, FileFormat, Quality
from convert_tool.infrastructure.converters.factory import build_converter_registry
from convert_tool.interfaces.http.app import create_app
from convert_tool.interfaces.http.container import Container
from convert_tool.interfaces.http.routers import _attachment, create_conversions

ROOT = Path(__file__).resolve().parents[1]


def settings_for(tmp_path: Path, **overrides) -> Settings:
    return Settings(
        storage_dir=tmp_path / "storage",
        web_dir=tmp_path / "web",
        open_browser=False,
        **overrides,
    )


def request_scope() -> dict:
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


def test_empty_upload_is_rejected(tmp_path):
    container = Container(settings_for(tmp_path))
    with pytest.raises(HTTPException) as raised:
        create_conversions(BackgroundTasks(), container, [], "docx")
    assert raised.value.status_code == 400


def test_single_file_size_limit(tmp_path):
    container = Container(settings_for(tmp_path, max_upload_mb=0))
    upload = UploadFile(file=io.BytesIO(b"data"), filename="a.txt", size=4)
    with pytest.raises(HTTPException) as raised:
        create_conversions(BackgroundTasks(), container, [upload], "docx")
    assert raised.value.status_code == 413
    assert "超过" in raised.value.detail


def test_attachment_header_encodes_non_ascii_name():
    header = _attachment("中文 结果.zip")
    assert header.startswith("attachment; filename*=UTF-8''")
    assert "中文" not in header
    assert "%" in header


def test_exception_handlers_status_and_message(tmp_path):
    app = create_app(settings_for(tmp_path))
    request = Request(request_scope())
    for error_type, status, message in (
        (TaskNotFoundError, 404, "任务不存在"),
        (UnsupportedFormatError, 400, "格式错误"),
        (UnsupportedConversionError, 400, "不支持转换"),
        (DomainError, 400, "通用领域错误"),
    ):
        response = app.exception_handlers[error_type](request, error_type(message))
        assert response.status_code == status
        assert message in response.body.decode("utf-8")

    for error_type in (StorageError, ConversionError):
        response = app.exception_handlers[error_type](
            request, error_type("C:\\Users\\secret\\blobs\\a.txt")
        )
        assert response.status_code == 500
        assert b"secret" not in response.body


def test_display_host_replaces_wildcard_addresses():
    from main import _display_host

    assert _display_host("0.0.0.0") == "127.0.0.1"
    assert _display_host("::") == "127.0.0.1"
    assert _display_host("") == "127.0.0.1"
    assert _display_host("192.168.1.10") == "192.168.1.10"


def test_pymupdf_prefers_modern_module(monkeypatch):
    fake = types.ModuleType("pymupdf")
    monkeypatch.setitem(sys.modules, "pymupdf", fake)
    assert pdf_module._pymupdf() is fake


def test_pymupdf_falls_back_to_fitz(monkeypatch):
    fake_fitz = types.ModuleType("fitz")
    monkeypatch.setitem(sys.modules, "pymupdf", None)
    monkeypatch.setitem(sys.modules, "fitz", fake_fitz)
    assert pdf_module._pymupdf() is fake_fitz


def test_text_to_docx_quality_is_high():
    registry = build_converter_registry(libreoffice_path=None)
    capability = registry.find(
        ConversionKey(FileFormat("txt"), FileFormat("docx"))
    )
    assert capability is not None
    assert capability.quality is Quality.HIGH


def test_pyproject_dependencies_match_requirements():
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    requirements = [
        line.strip()
        for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    assert requirements
    for requirement in requirements:
        assert f'"{requirement}"' in pyproject
