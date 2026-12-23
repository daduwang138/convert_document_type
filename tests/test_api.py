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
    download_archive,
    download_result,
    query_tasks,
    schedule_conversions,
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
        schedule_conversions(BackgroundTasks(), container, [upload("mystery.xyz", b"data")], "pdf")


def test_encrypted_pdf_requires_password(container):
    with pytest.raises(PdfPasswordRequiredError):
        schedule_conversions(
            BackgroundTasks(),
            container,
            [upload("locked.pdf", encrypted_pdf())],
            "txt",
        )


def test_encrypted_pdf_rejects_wrong_password(container):
    with pytest.raises(PdfPasswordInvalidError):
        schedule_conversions(
            BackgroundTasks(),
            container,
            [upload("locked.pdf", encrypted_pdf())],
            "txt",
            "bad",
        )


def test_encrypted_pdf_converts_with_password(container):
    response = schedule_conversions(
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
        response = schedule_conversions(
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
    disposition = result.headers["content-disposition"]
    assert disposition == "attachment; filename*=UTF-8''note.docx"

    archive = download_archive(ArchiveRequest(task_ids=response.task_ids), container)
    assert archive.media_type == "application/zip"
    assert "attachment" in archive.headers["content-disposition"]

    stream, filename = container.build_archive.execute(response.task_ids)
    with zipfile.ZipFile(stream) as archive_file:
        assert archive_file.namelist() == ["note.docx", "memo.docx"]
    stream.close()
    assert filename.endswith(".zip")


def test_operation_route_declares_expected_form_params():
    """路由签名的参数名是操作参数的唯一来源；增删表单字段必须是有意为之。"""
    from convert_tool.interfaces.http.routers import _OPERATION_PARAM_NAMES

    assert len(_OPERATION_PARAM_NAMES) == 50
    assert {"action", "mode", "pages", "password", "field_type"} <= _OPERATION_PARAM_NAMES
    assert not _OPERATION_PARAM_NAMES & {"container", "files", "operation"}


def test_operation_form_fields_reach_use_case_over_http(settings, monkeypatch):
    """走真实 HTTP 层：已声明的表单字段被转发，未声明字段被丢弃，未传字段不出现。"""
    from fastapi.testclient import TestClient

    captured: dict[str, object] = {}
    app = create_app(settings)

    def capture(operation, sources, params):
        captured["operation"] = operation
        captured["params"] = dict(params)
        raise DomainError("捕获后终止")

    monkeypatch.setattr(app.state.container.run_operation_task, "create", capture)
    try:
        with TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False) as client:
            response = client.post(
                "/api/operations",
                data={"operation": "manage_pages", "action": "merge", "not_a_field": "x"},
                files={"files": ("a.pdf", b"%PDF-1.4\n%%EOF\n")},
            )
    finally:
        app.state.container.close()

    assert response.status_code == 400
    assert captured["params"] == {"action": "merge"}


def test_conversion_form_defaults_are_none_over_http(settings, monkeypatch):
    """不传可选表单字段时，入口逻辑收到的是 None 而不是 FastAPI 的默认占位对象。"""
    from fastapi.testclient import TestClient

    captured: dict[str, object] = {}
    app = create_app(settings)

    def capture(sources, target, layout=None, image_options=None):
        captured["layout"] = layout
        captured["image_options"] = image_options
        captured["password_source"] = sources[0].name
        return ("t1",)

    monkeypatch.setattr(app.state.container.create_batch, "execute", capture)
    try:
        with TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False) as client:
            response = client.post(
                "/api/conversions",
                data={"target_format": "docx"},
                files={"files": ("a.txt", b"hello")},
            )
    finally:
        app.state.container.close()

    assert response.status_code == 200
    assert captured == {"layout": None, "image_options": None, "password_source": "a.txt"}


def test_foreign_host_header_is_rejected_over_http(settings):
    """DNS 重绑定：攻击者域名解析到本机时，Host 头不是回环地址，请求必须被拒。"""
    from fastapi.testclient import TestClient

    app = create_app(settings)
    try:
        with TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False) as client:
            response = client.get("/api/tasks", headers={"Host": "evil.example:8000"})
    finally:
        app.state.container.close()

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "http_400"


def test_cross_origin_write_is_rejected_over_http(settings):
    """跨站表单 POST 不需要预检；浏览器一定带 Origin，据此拒绝其它网页提交的任务。"""
    from fastapi.testclient import TestClient

    app = create_app(settings)
    try:
        with TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False) as client:
            response = client.post(
                "/api/conversions",
                data={"target_format": "docx"},
                files={"files": ("a.txt", b"hello")},
                headers={"Origin": "https://evil.example"},
            )
    finally:
        app.state.container.close()

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "http_403"


def test_ocr_analyze_corrupt_pdf_returns_client_error_not_500(settings):
    """文件头伪装成 PDF 但内容损坏时，文档分析应返回可读的客户端错误。"""
    from fastapi.testclient import TestClient

    app = create_app(settings)
    try:
        with TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False) as client:
            response = client.post(
                "/api/ocr/analyze",
                files={
                    "files": (
                        "broken.pdf",
                        b"%PDF-1.4\ngarbage garbage\n%%EOF\n",
                        "application/pdf",
                    )
                },
            )
    finally:
        app.state.container.close()

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "unsupported_format"
    assert "无法打开 PDF" in response.json()["detail"]
    assert "broken.pdf" in response.json()["detail"]
