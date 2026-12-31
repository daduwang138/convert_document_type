"""P1-01 产物形态上报、持久化、任务接口返回与 PDF→Word 上报链路。"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from convert_tool.application.dto import TaskSnapshot
from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.value_objects import (
    ArtifactInfo,
    ConversionKey,
    Document,
    FileFormat,
    LayoutMode,
    TaskStatus,
)
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.persistence.serialization import task_from_dict, task_to_dict

NOW = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)


def _task(layout: LayoutMode | None = None) -> ConversionTask:
    return ConversionTask.create(
        "t-art",
        Document("f1", "a.pdf", FileFormat("pdf"), 100),
        FileFormat("docx"),
        NOW,
        layout=layout,
    )


def test_artifact_info_validation_and_legacy_payload():
    with pytest.raises(ValueError):
        ArtifactInfo(kind="unknown")
    with pytest.raises(ValueError):
        ArtifactInfo(kind="reflow", textbox_ratio=1.5)

    legacy = task_to_dict(_task())
    legacy.pop("artifact_info")
    restored = task_from_dict(legacy)
    assert restored.artifact_info is None
    assert TaskSnapshot.from_task(restored).artifact_kind is None
    assert ArtifactInfo.from_dict({"kind": "invalid"}) is None


def test_task_complete_and_requeue_manage_artifact_info(tmp_path):
    from convert_tool.infrastructure.persistence.sqlite_task_repository import SqliteTaskRepository

    repo = SqliteTaskRepository(tmp_path / "tasks.sqlite3")
    info = ArtifactInfo(
        kind="fixed",
        textbox_ratio=1.0,
        table_count=2,
        page_count_match=True,
        source_pages=3,
        output_pages=3,
    )
    task = _task(LayoutMode.FIXED)
    repo.add(task)
    task.start(NOW)
    repo.update(task, expected_version=0)
    task.complete(Document("t-art", "a.docx", FileFormat("docx"), 123), NOW, artifact=info)
    repo.update(task, expected_version=1)

    stored = repo.get(task.id)
    assert stored is not None and stored.artifact_info == info
    snap = TaskSnapshot.from_task(stored)
    assert (snap.artifact_kind, snap.textbox_ratio, snap.table_count) == ("fixed", 1.0, 2)
    assert (snap.page_count_match, snap.source_pages, snap.output_pages) == (True, 3, 3)
    assert snap.layout == "fixed"

    failed = _task()
    failed.artifact_info = info
    failed.start(NOW)
    failed.fail("网络中断", NOW)
    failed.requeue(NOW)
    assert failed.artifact_info is None


def test_execute_conversion_use_case_persists_reported_artifact(tmp_path):
    from convert_tool.application.use_cases.conversion import ExecuteConversionUseCase
    from convert_tool.infrastructure.persistence.sqlite_task_repository import SqliteTaskRepository

    class ReportingRunner:
        def run(self, task, on_progress=None, on_artifact=None):
            if on_artifact is not None:
                on_artifact(
                    ArtifactInfo(
                        kind="reflow",
                        textbox_ratio=0.0,
                        table_count=1,
                        page_count_match=None,
                        source_pages=2,
                    )
                )
            return Document(task.id, "a.docx", FileFormat("docx"), 200)

    repo = SqliteTaskRepository(tmp_path / "tasks.sqlite3")
    task = _task(LayoutMode.FLOW)
    repo.add(task)
    ExecuteConversionUseCase(repo, ReportingRunner(), lambda: NOW).execute(task.id)

    stored = repo.get(task.id)
    assert stored is not None and stored.status is TaskStatus.COMPLETED
    assert stored.artifact_info is not None
    assert stored.artifact_info.kind == "reflow"
    # 显式 flow 未核验页数：None 如实表示未核验，而不是伪装成一致。
    assert stored.artifact_info.page_count_match is None


def test_tasks_endpoint_response_schema_includes_artifact_fields(tmp_path):
    from starlette.responses import Response

    from convert_tool.config.settings import Settings
    from convert_tool.interfaces.http.container import Container
    from convert_tool.interfaces.http.routers import query_tasks

    container = Container(
        Settings(storage_dir=tmp_path / "storage", web_dir=tmp_path / "web", open_browser=False)
    )
    task = _task()
    task.artifact_info = ArtifactInfo(kind="fixed", textbox_ratio=1.0, table_count=0)
    container._tasks.add(task)

    snapshots = query_tasks(container, Response(), ids=task.id, limit=None)
    assert len(snapshots) == 1 and snapshots[0].artifact_kind == "fixed"

    app = container.create_app() if hasattr(container, "create_app") else None
    if app is None:
        from convert_tool.interfaces.http.app import create_app

        app = create_app(
            Settings(
                storage_dir=tmp_path / "storage2", web_dir=tmp_path / "web", open_browser=False
            )
        )
    schema = app.openapi()["components"]["schemas"]["TaskSnapshot"]["properties"]
    for field in (
        "artifact_kind",
        "textbox_ratio",
        "table_count",
        "page_count_match",
        "source_pages",
        "output_pages",
        "layout",
    ):
        assert field in schema


def test_docx_structure_shared_with_tool_and_counts(tmp_path):
    from docx import Document as DocxDocument

    from convert_tool.infrastructure.converters.docx_structure import (
        artifact_info_from_docx,
        inspect_docx,
    )
    from tools.eval_docx_structure import inspect_docx as tool_inspect

    target = tmp_path / "mixed.docx"
    doc = DocxDocument()
    doc.add_paragraph("正文段落")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "单元格"
    doc.save(str(target))

    assert inspect_docx(target) == tool_inspect(target)
    info = artifact_info_from_docx(target, source_pages=2, output_pages=3)
    assert info is not None
    assert info.kind == "reflow" and info.table_count == 1
    assert info.textbox_ratio == 0.0 and info.page_count_match is False


def _make_pdf(path: Path, pages: int = 1, two_columns: bool = False) -> None:
    import pymupdf

    document = pymupdf.open()
    for _ in range(pages):
        page = document.new_page(width=595, height=842)
        if two_columns:
            for index in range(60):
                y = 30 + index * 12
                page.insert_text((30, y), f"Left line {index}")
                page.insert_text((340, y), f"Right line {index}")
        else:
            page.insert_text((72, 100), "Artifact form sample line", fontsize=12)
    document.save(str(path))
    document.close()


def test_pdf_to_docx_fixed_reports_fixed_and_page_match(tmp_path):
    from convert_tool.infrastructure.converters.pdf import PdfToDocxConverter

    pdf = tmp_path / "fixed.pdf"
    _make_pdf(pdf)
    reported: list[ArtifactInfo] = []
    context = ConversionContext(
        key=ConversionKey(FileFormat("pdf"), FileFormat("docx")),
        source_path=pdf,
        target_path=tmp_path / "out.docx",
        layout=LayoutMode.FIXED,
        report_artifact=reported.append,
    )
    PdfToDocxConverter(scanned_fallback=None, docx_page_counter=lambda _p: 1).convert(context)

    assert len(reported) == 1
    assert reported[0].kind == "fixed"
    assert reported[0].textbox_ratio == 1.0
    assert reported[0].page_count_match is True


def test_pdf_to_docx_auto_single_column_two_col_guard_reports_editable(tmp_path):
    """自动模式单页高密度多栏优先可重排/混合，不再整份落版为文本框。"""
    from convert_tool.infrastructure.converters.pdf import PdfToDocxConverter

    pdf = tmp_path / "two-col.pdf"
    _make_pdf(pdf, two_columns=True)
    reported: list[ArtifactInfo] = []
    context = ConversionContext(
        key=ConversionKey(FileFormat("pdf"), FileFormat("docx")),
        source_path=pdf,
        target_path=tmp_path / "auto.docx",
        layout=None,  # 自动模式
        report_artifact=reported.append,
    )
    PdfToDocxConverter(scanned_fallback=None, docx_page_counter=lambda _p: 1).convert(context)

    assert reported and reported[-1].kind in {"reflow", "mixed"}
    assert reported[-1].textbox_ratio == 0.0


def test_pdf_to_docx_explicit_flow_does_not_launch_office_for_report(tmp_path, monkeypatch):
    from convert_tool.infrastructure.converters import page_guard
    from convert_tool.infrastructure.converters.pdf import PdfToDocxConverter

    def forbidden(_path):
        raise AssertionError("显式 flow 的产物上报不应为统计页数额外启动 Office")

    monkeypatch.setattr(page_guard, "rendered_docx_page_count", forbidden)
    pdf = tmp_path / "flow.pdf"
    _make_pdf(pdf)
    reported: list[ArtifactInfo] = []
    context = ConversionContext(
        key=ConversionKey(FileFormat("pdf"), FileFormat("docx")),
        source_path=pdf,
        target_path=tmp_path / "flow.docx",
        layout=LayoutMode.FLOW,
        report_artifact=reported.append,
    )
    PdfToDocxConverter(scanned_fallback=None).convert(context)

    assert reported and reported[-1].kind == "reflow"
    assert reported[-1].page_count_match is None
    assert reported[-1].source_pages == 1
