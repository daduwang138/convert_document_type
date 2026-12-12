from __future__ import annotations

import io
import zipfile

import pytest
from fastapi import BackgroundTasks, UploadFile
from fastapi.responses import Response

from convert_tool.config.settings import Settings
from convert_tool.domain.exceptions import (
    DomainError,
    PdfPasswordInvalidError,
    PdfPasswordRequiredError,
    UnsupportedConversionError,
)
from convert_tool.interfaces.http.app import create_app
from convert_tool.interfaces.http.container import Container
from convert_tool.interfaces.http.routers import (
    create_conversions,
    download_archive,
    download_result,
    query_tasks,
)
from convert_tool.interfaces.http.schemas import ArchiveRequest


def upload(name: str, data: bytes) -> UploadFile:
    return UploadFile(file=io.BytesIO(data), filename=name, size=len(data))


def encrypted_pdf() -> bytes:
    pymupdf = pytest.importorskip("pymupdf")
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "secret content")
    data = document.tobytes(
        encryption=pymupdf.PDF_ENCRYPT_AES_256,
        user_pw="u1",
        owner_pw="o1",
    )
    document.close()
    return data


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
    paths = schema["paths"]
    assert {"/api/transformations", "/api/conversions", "/api/tasks"} <= set(paths)
    assert "delete" in paths["/api/tasks/{task_id}"]
    assert "delete" in paths["/api/tasks"]


def test_unknown_conversion_is_rejected(container):
    with pytest.raises(UnsupportedConversionError):
        create_conversions(BackgroundTasks(), container, [upload("mystery.xyz", b"data")], "pdf")


def test_encrypted_pdf_requires_password(container):
    with pytest.raises(PdfPasswordRequiredError):
        create_conversions(
            BackgroundTasks(),
            container,
            [upload("locked.pdf", encrypted_pdf())],
            "txt",
        )


def test_encrypted_pdf_rejects_wrong_password(container):
    with pytest.raises(PdfPasswordInvalidError):
        create_conversions(
            BackgroundTasks(),
            container,
            [upload("locked.pdf", encrypted_pdf())],
            "txt",
            "bad",
        )


def test_encrypted_pdf_converts_with_password(container):
    response = create_conversions(
        BackgroundTasks(),
        container,
        [upload("locked.pdf", encrypted_pdf())],
        "txt",
        "u1",
    )
    assert len(response.task_ids) == 1


def test_tasks_start_empty(container):
    assert query_tasks(container, Response(), ids=None, limit=None) == []


def test_query_limit_reports_total_count(container):
    response = Response()
    assert query_tasks(container, response, ids=None, limit=1) == []
    assert response.headers["X-Total-Count"] == "0"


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
                upload("note.txt", "你好，世界".encode()),
                upload("memo.md", "# 标题\n正文".encode()),
            ],
            "docx",
        )
    except UnsupportedConversionError as error:
        pytest.skip(f"当前环境转换依赖未就绪: {error}")

    for pending in background.tasks:
        pending.func(*pending.args, **pending.kwargs)

    tasks = query_tasks(container, Response(), ids=",".join(response.task_ids), limit=None)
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
