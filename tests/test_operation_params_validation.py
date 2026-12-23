"""文档操作参数：提交边界校验与页码表达式错误归一。"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from fastapi import UploadFile

from convert_tool.cli import main
from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.domain.value_objects import OperationType
from convert_tool.infrastructure.operations.params import (
    parse_page_selection,
    validate_operation_params,
)
from convert_tool.interfaces.http.container import Container
from convert_tool.interfaces.http.routers import submit_operation
from tests.conftest import settings_for

VALID_PARAMS: dict[OperationType, dict[str, str]] = {
    OperationType.MANAGE_PAGES: {"action": "extract", "pages": "1"},
    OperationType.SPLIT_PDF: {},
    OperationType.ROTATE_PDF: {"angle": "90"},
    OperationType.CROP_PDF: {},
    OperationType.ADD_PAGE_NUMBERS: {},
    OperationType.ADD_WATERMARK: {"text": "内部资料"},
    OperationType.IMAGES_TO_PDF: {},
    OperationType.MERGE_DOCUMENTS: {},
    OperationType.MERGE_DOCUMENTS_IMAGES: {"format": "png", "dpi": "150", "quality": "88"},
    OperationType.MERGE_WORD: {},
    OperationType.MERGE_PRESENTATION: {},
    OperationType.IMAGE_COLLAGE: {"gap": "12"},
    OperationType.PDF_OPTIMIZE: {},
    OperationType.PDF_PASSWORD: {"action": "encrypt", "user_pw": "pw"},
    OperationType.CONTENT_CLEANUP: {},
    OperationType.FILL_PDF_FORM: {"fields": '{"name": "v"}'},
    OperationType.PDF_EDIT_TEXT: {"replacements": '[{"old": "a", "new": "b"}]'},
    OperationType.PDF_EDIT_CONTENT: {"replacements": '[{"old": "a", "new": "b"}]'},
    OperationType.PDF_ANNOTATIONS: {},
    OperationType.PDF_COMPARE: {},
    OperationType.PDF_OUTLINE: {},
    OperationType.EXTRACT_FIELDS: {"template": "invoice"},
    OperationType.INVOICE_LEDGER: {},
    OperationType.CLASSIFY_ARCHIVE: {},
}


def test_valid_params_cover_every_operation_type():
    assert set(VALID_PARAMS) == set(OperationType)
    for operation, params in VALID_PARAMS.items():
        assert validate_operation_params(operation, params) == params


@pytest.mark.parametrize(
    ("operation", "params"),
    [
        (OperationType.MANAGE_PAGES, {"action": "bogus"}),
        (OperationType.MANAGE_PAGES, {"action": "extract", "pages": "abc"}),
        (OperationType.MANAGE_PAGES, {"action": "delete", "pages": ""}),
        (OperationType.MANAGE_PAGES, {"action": "insert_blank", "pages": "1-a"}),
        (OperationType.ROTATE_PDF, {"angle": "45"}),
        (OperationType.CROP_PDF, {"left": "50"}),
        (OperationType.ADD_PAGE_NUMBERS, {"position": "middle"}),
        (OperationType.ADD_WATERMARK, {}),
        (OperationType.MERGE_DOCUMENTS, {"bookmark": "maybe"}),
        (OperationType.MERGE_DOCUMENTS_IMAGES, {"format": "webp"}),
        (OperationType.MERGE_DOCUMENTS_IMAGES, {"dpi": "999"}),
        (OperationType.IMAGE_COLLAGE, {"direction": "diagonal"}),
        (OperationType.IMAGE_COLLAGE, {"gap": "x"}),
        (OperationType.IMAGE_COLLAGE, {"background": "#zzzzzz"}),
        (OperationType.PDF_OPTIMIZE, {"mode": "ultra"}),
        (OperationType.PDF_PASSWORD, {"action": "decrypt"}),
        (OperationType.PDF_PASSWORD, {"action": "encrypt"}),
        (OperationType.CONTENT_CLEANUP, {"mode": "bogus"}),
        (OperationType.FILL_PDF_FORM, {"fields": "not-json"}),
        (OperationType.PDF_EDIT_TEXT, {"replacements": "[]"}),
        (OperationType.PDF_EDIT_CONTENT, {"action": "update_text"}),
        (OperationType.PDF_ANNOTATIONS, {"pages": "abc"}),
        (OperationType.PDF_COMPARE, {"mode": "bogus"}),
        (OperationType.EXTRACT_FIELDS, {"template": "unknown"}),
        (OperationType.CLASSIFY_ARCHIVE, {"min_fields": "0"}),
    ],
)
def test_invalid_params_rejected_with_business_error(operation, params):
    with pytest.raises(InvalidOperationInputError):
        validate_operation_params(operation, params)


@pytest.mark.parametrize(
    ("operation", "params"),
    [
        (
            OperationType.PDF_EDIT_CONTENT,
            {"action": "update_text", "replacements": '[{"old":"a","new":"b"}]', "page": "inf"},
        ),
        (
            OperationType.PDF_EDIT_CONTENT,
            {"action": "update_text", "replacements": '[{"old":"a","new":"b"}]', "page": "1e309"},
        ),
        (
            OperationType.PDF_EDIT_CONTENT,
            {"action": "update_text", "replacements": '[{"old":"a","new":"b"}]', "page": "1.9"},
        ),
        (OperationType.PDF_EDIT_CONTENT, {"action": "insert_image", "rect": "nan,0,10,10"}),
        (OperationType.PDF_EDIT_CONTENT, {"action": "insert_image", "rect": "0,0,inf,10"}),
        (
            OperationType.MANAGE_PAGES,
            {"action": "toc", "toc": '[{"title":"a","page":1e309,"level":1}]'},
        ),
        (
            OperationType.MANAGE_PAGES,
            {"action": "toc", "toc": '[{"title":"a","page":1.9,"level":1}]'},
        ),
        (OperationType.FILL_PDF_FORM, {"fields": '{"a": NaN}'}),
        (OperationType.PDF_EDIT_TEXT, {"replacements": '[{"old":"a","new":Infinity}]'}),
    ],
)
def test_non_finite_and_fractional_params_rejected_with_business_error(operation, params):
    with pytest.raises(InvalidOperationInputError):
        validate_operation_params(operation, params)


def test_page_selection_wraps_syntax_error_as_business_error():
    with pytest.raises(InvalidOperationInputError, match="页码表达式"):
        parse_page_selection("abc", 3)
    with pytest.raises(InvalidOperationInputError, match="页码表达式"):
        parse_page_selection("1-a", 3)
    with pytest.raises(InvalidOperationInputError):
        parse_page_selection(",", 3)
    assert parse_page_selection("1-3,2", 5) == [0, 1, 2]
    assert parse_page_selection("-2", 5) == [0, 1]
    assert parse_page_selection("2-", 4) == [1, 2, 3]


def _pdf_bytes() -> bytes:
    import pymupdf

    document = pymupdf.open()
    document.new_page().insert_text((72, 72), "hello")
    data = document.tobytes()
    document.close()
    return data


def test_http_submit_rejects_invalid_params_before_storing_blobs(tmp_path):
    container = Container(settings_for(tmp_path))
    data = _pdf_bytes()
    upload = UploadFile(file=io.BytesIO(data), filename="a.pdf", size=len(data))

    with pytest.raises(InvalidOperationInputError):
        submit_operation(container, [upload], "rotate_pdf", {"angle": "45"})

    assert container.query_tasks.count() == 0
    blobs = tmp_path / "storage" / "blobs"
    assert not list(blobs.iterdir())


def test_http_submit_accepts_valid_params(tmp_path):
    container = Container(settings_for(tmp_path))
    data = _pdf_bytes()
    upload = UploadFile(file=io.BytesIO(data), filename="a.pdf", size=len(data))

    task_id = submit_operation(
        container, [upload], "manage_pages", {"action": "extract", "pages": "1"}
    )

    assert task_id
    assert container.query_tasks.count() == 1


def _pdf(path: Path) -> None:
    import pymupdf

    document = pymupdf.open()
    document.new_page().insert_text((72, 72), "hello")
    document.save(path)
    document.close()


def test_cli_ops_invalid_param_exits_2(tmp_path, capsys):
    pdf = tmp_path / "a.pdf"
    _pdf(pdf)
    out = tmp_path / "out.pdf"

    code = main(["ops", "rotate_pdf", str(pdf), "-p", "angle=45", "-o", str(out)])

    assert code == 2
    assert "参数错误" in capsys.readouterr().err
    assert not out.exists()


def test_cli_batch_invalid_params_exit_2_before_running(tmp_path, capsys):
    pdf = tmp_path / "a.pdf"
    _pdf(pdf)
    template = tmp_path / "rules.json"
    template.write_text(
        json.dumps([{"operation": "add_page_numbers", "params": {"start": "abc"}}]),
        encoding="utf-8",
    )

    code = main(["batch", str(pdf), "--template", str(template), "-o", str(tmp_path / "out")])

    assert code == 2
    assert "参数错误" in capsys.readouterr().err


@pytest.mark.parametrize(
    "form",
    [
        {
            "operation": "pdf_edit_content",
            "action": "update_text",
            "replacements": '[{"old":"hello","new":"world"}]',
            "page": "inf",
        },
        {
            "operation": "manage_pages",
            "action": "toc",
            "toc": '[{"title":"a","page":1e309,"level":1}]',
        },
    ],
)
def test_http_non_finite_operation_params_return_400_not_500(tmp_path, form):
    from fastapi.testclient import TestClient

    from convert_tool.interfaces.http.app import create_app

    app = create_app(settings_for(tmp_path))
    try:
        with TestClient(app, base_url="http://127.0.0.1", raise_server_exceptions=False) as client:
            response = client.post(
                "/api/operations",
                data=form,
                files={"files": ("a.pdf", _pdf_bytes(), "application/pdf")},
            )
    finally:
        app.state.container.close()

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_operation_input"
