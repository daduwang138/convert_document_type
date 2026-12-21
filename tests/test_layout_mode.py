"""版面模式（可编辑 / 保留原版式）贯通测试：解析、持久化、引擎选择、API 校验。"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture
def container(tmp_path):
    from convert_tool.config.settings import Settings
    from convert_tool.interfaces.http.container import Container

    return Container(
        Settings(storage_dir=tmp_path / "storage", web_dir=tmp_path / "web", open_browser=False)
    )


def test_layout_mode_parse_follows_global_default_on_blank():
    from convert_tool.domain.value_objects import LayoutMode

    assert LayoutMode.parse(None) is None
    assert LayoutMode.parse("") is None
    assert LayoutMode.parse("   ") is None


def test_layout_mode_parse_accepts_known_values_case_insensitively():
    from convert_tool.domain.value_objects import LayoutMode

    assert LayoutMode.parse("flow") is LayoutMode.FLOW
    assert LayoutMode.parse("FIXED") is LayoutMode.FIXED
    assert LayoutMode.parse(LayoutMode.FIXED) is LayoutMode.FIXED


def test_layout_mode_parse_rejects_unknown_value():
    from convert_tool.domain.value_objects import LayoutMode

    with pytest.raises(ValueError):
        LayoutMode.parse("mixed")


def test_task_layout_survives_serialization(tmp_path):
    from convert_tool.domain.entities import ConversionTask
    from convert_tool.domain.value_objects import Document, FileFormat, LayoutMode
    from convert_tool.infrastructure.persistence.serialization import (
        task_from_dict,
        task_to_dict,
    )

    task = ConversionTask.create(
        task_id="t1",
        source=Document(file_id="f1", name="a.pdf", format=FileFormat("pdf"), size=10),
        target_format=FileFormat("docx"),
        now=datetime(2026, 12, 13, 10, 0, 0),
        layout=LayoutMode.FIXED,
    )
    restored = task_from_dict(task_to_dict(task))
    assert restored.layout is LayoutMode.FIXED


def test_legacy_task_payload_without_layout_is_compatible():
    from convert_tool.infrastructure.persistence.serialization import task_from_dict

    payload = {
        "id": "t1",
        "source": {"file_id": "f1", "name": "a.pdf", "format": "pdf", "size": 10},
        "target_format": "docx",
        "created_at": "2026-12-13T10:00:00",
        "updated_at": "2026-12-13T10:00:00",
        "status": "pending",
        "progress": 0,
    }
    assert task_from_dict(payload).layout is None


def test_converter_prefers_task_layout_over_env(tmp_path, monkeypatch):
    """任务带了模式就以任务为准：env 关、任务要固定版式 → 走固定版式。"""
    from convert_tool.domain.value_objects import ConversionKey, FileFormat, LayoutMode
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.pdf import PdfToDocxConverter

    monkeypatch.delenv("CONVERT_PDF_FIXED_LAYOUT", raising=False)
    converter = PdfToDocxConverter(scanned_fallback=None, max_pages=50)
    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))

    fixed = ConversionContext(
        key=key,
        source_path=tmp_path / "a.pdf",
        target_path=tmp_path / "a.docx",
        layout=LayoutMode.FIXED,
    )
    flow = ConversionContext(
        key=key,
        source_path=tmp_path / "a.pdf",
        target_path=tmp_path / "a.docx",
        layout=LayoutMode.FLOW,
    )
    default = ConversionContext(
        key=key,
        source_path=tmp_path / "a.pdf",
        target_path=tmp_path / "a.docx",
    )

    assert converter._use_fixed_layout(fixed) is True
    assert converter._use_fixed_layout(flow) is False
    assert converter._use_fixed_layout(default) is False

    # 任务明确要流式时，即使全局开关打开也不应走固定版式
    monkeypatch.setenv("CONVERT_PDF_FIXED_LAYOUT", "1")
    assert converter._use_fixed_layout(flow) is False
    assert converter._use_fixed_layout(default) is True


def test_api_rejects_unknown_layout(container):
    """非法模式值在入口就被挡住，而不是悄悄按默认跑。"""
    from fastapi import BackgroundTasks, HTTPException

    from convert_tool.interfaces.http.routers import schedule_conversions
    from tests.test_api import upload

    with pytest.raises(HTTPException) as error:
        schedule_conversions(
            BackgroundTasks(),
            container,
            [upload("note.txt", b"hello")],
            "docx",
            None,
            "mixed",
        )
    assert error.value.status_code == 400


def test_api_accepts_layout_and_persists_it(container):
    from fastapi import BackgroundTasks
    from starlette.responses import Response

    from convert_tool.domain.value_objects import LayoutMode
    from convert_tool.interfaces.http.routers import query_tasks, schedule_conversions
    from tests.test_api import upload

    response = schedule_conversions(
        BackgroundTasks(),
        container,
        [upload("note.txt", b"hello")],
        "docx",
        None,
        "fixed",
    )
    tasks = query_tasks(container, Response(), ids=",".join(response.task_ids), limit=None)
    assert tasks
    stored = container._tasks.get(response.task_ids[0])
    assert stored.layout is LayoutMode.FIXED


def test_flow_single_page_multicolumn_auto_fallback_to_fixed(tmp_path):
    """单页多栏流式会混排栏序：flow/默认模式自动回退定位式，显式 fixed 不走此分支。"""
    import pymupdf

    from convert_tool.domain.value_objects import ConversionKey, FileFormat, LayoutMode
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.fidelity.decision import Route, decide
    from convert_tool.infrastructure.converters.pdf import PdfToDocxConverter

    pdf = tmp_path / "two-columns.pdf"
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    for index in range(60):
        y = 30 + index * 12
        page.insert_text((30, y), f"Left line {index}")
        page.insert_text((340, y), f"Right line {index}")
    document.save(str(pdf))
    document.close()

    converter = PdfToDocxConverter(scanned_fallback=None, max_pages=50)
    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    flow = ConversionContext(
        key=key, source_path=pdf, target_path=tmp_path / "a.docx", layout=LayoutMode.FLOW
    )
    fixed = ConversionContext(
        key=key, source_path=pdf, target_path=tmp_path / "b.docx", layout=LayoutMode.FIXED
    )
    assert decide(converter._collect_facts(flow, 1, False)).route is Route.FIXED_LAYOUT
    assert decide(converter._collect_facts(fixed, 1, False)).route is Route.FIXED


def test_single_page_multicolumn_fallback_skips_plain_single_column(tmp_path):
    import pymupdf

    from convert_tool.domain.value_objects import ConversionKey, FileFormat, LayoutMode
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.fidelity.decision import Route, decide
    from convert_tool.infrastructure.converters.pdf import PdfToDocxConverter

    pdf = tmp_path / "single-column.pdf"
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    for index in range(8):
        page.insert_text((40, 60 + index * 30), f"Single column body line number {index}")
    document.save(str(pdf))
    document.close()
    converter = PdfToDocxConverter(scanned_fallback=None, max_pages=50)
    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    flow = ConversionContext(
        key=key, source_path=pdf, target_path=tmp_path / "a.docx", layout=LayoutMode.FLOW
    )
    assert decide(converter._collect_facts(flow, 1, False)).route is Route.PDF2DOCX
