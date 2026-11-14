from __future__ import annotations

import io
import zipfile

import pytest
from fastapi import BackgroundTasks, UploadFile

from convert_tool.config.settings import Settings
from convert_tool.domain.exceptions import DomainError, UnsupportedConversionError
from convert_tool.interfaces.http.app import create_app
from convert_tool.interfaces.http.container import Container
from convert_tool.interfaces.http.routers import (
    create_conversions,
    download_archive,
    download_result,
    list_capabilities,
    query_tasks,
)
from convert_tool.interfaces.http.schemas import ArchiveRequest


def upload(name: str, data: bytes) -> UploadFile:
    return UploadFile(file=io.BytesIO(data), filename=name, size=len(data))


@pytest.fixture
def settings(tmp_path):
    return Settings(
        storage_dir=tmp_path / "storage",
        web_dir=tmp_path / "web",
        open_browser=False,
    )


@pytest.fixture
def container(settings):
    return Container(settings)


def test_app_factory_registers_routes(settings):
    schema = create_app(settings).openapi()
    assert {"/api/capabilities", "/api/conversions", "/api/tasks"} <= set(schema["paths"])


def test_capabilities_expose_quality_and_availability(container):
    payload = list_capabilities(container)
    assert payload
    assert {"source", "target", "quality", "available"} <= set(payload[0].model_dump())
    assert any(item.source == "pdf" and item.target == "docx" for item in payload)


def test_unknown_conversion_is_rejected(container):
    with pytest.raises(UnsupportedConversionError):
        create_conversions(
            BackgroundTasks(), container, [upload("mystery.xyz", b"data")], "pdf"
        )


def test_tasks_start_empty(container):
    assert query_tasks(container, ids=None) == []


def test_archive_without_results_is_rejected(container):
    with pytest.raises(DomainError):
        download_archive(ArchiveRequest(task_ids=["missing"]), container)


def test_batch_conversion_end_to_end(container):
    pytest.importorskip("docx")
    background = BackgroundTasks()
    try:
        response = create_conversions(
            background,
            container,
            [
                upload("note.txt", "你好，世界".encode("utf-8")),
                upload("memo.md", "# 标题\n正文".encode("utf-8")),
            ],
            "docx",
        )
    except UnsupportedConversionError as error:
        pytest.skip(f"当前环境转换依赖未就绪: {error}")

    for pending in background.tasks:
        pending.func(*pending.args, **pending.kwargs)

    tasks = query_tasks(container, ids=",".join(response.task_ids))
    assert len(tasks) == 2
    assert all(task.status == "completed" and task.progress == 100 for task in tasks)

    result = download_result(response.task_ids[0], container)
    assert result.path.exists()
    assert result.path.read_bytes()[:2] == b"PK"

    archive = download_archive(ArchiveRequest(task_ids=response.task_ids), container)
    assert archive.media_type == "application/zip"
    assert "attachment" in archive.headers["content-disposition"]

    stream, filename = container.build_archive.execute(response.task_ids)
    with zipfile.ZipFile(stream) as archive_file:
        assert archive_file.namelist() == ["note.docx", "memo.docx"]
    stream.close()
    assert filename.endswith(".zip")
