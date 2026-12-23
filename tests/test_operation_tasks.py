from __future__ import annotations

import io
import json
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from convert_tool.application.dto import SourceContent
from convert_tool.application.use_cases.deletion import DeleteTasksUseCase
from convert_tool.application.use_cases.operations import OperationTaskUseCase
from convert_tool.application.use_cases.queries import QueryTasksUseCase
from convert_tool.application.use_cases.resume import ResumeTaskUseCase
from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import DomainError, TaskCancelledError
from convert_tool.domain.value_objects import (
    BlobRef,
    Document,
    FileFormat,
    OperationCapability,
    OperationType,
    TaskStatus,
)
from convert_tool.infrastructure.persistence.json_task_repository import JsonFileTaskRepository
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from convert_tool.interfaces.http.app import create_app
from tests.conftest import NOW, settings_for

PDF_BYTES = b"%PDF-1.4\n%%EOF\n"


def source(name: str, data: bytes = PDF_BYTES) -> SourceContent:
    return SourceContent(name=name, stream=io.BytesIO(data), size=len(data))


def id_sequence(*values: str):
    iterator = iter(values)
    return lambda: next(iterator)


def make_pdf(path: Path, text: str) -> None:
    pymupdf = pytest.importorskip("pymupdf")
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), text)
    document.save(path)
    document.close()


class StubCatalog:
    capability = OperationCapability(
        operation=OperationType.MANAGE_PAGES,
        label="管理页面",
        result_name="managed.pdf",
        result_format=FileFormat("pdf"),
        min_files=1,
        max_files=None,
        available=True,
    )

    def capabilities(self):
        return (self.capability,)

    def require(self, operation):
        return self.capability


class StubRunner:
    def __init__(self, behavior=None) -> None:
        self._behavior = behavior
        self.calls: list[tuple[OperationType, tuple[str, ...], dict[str, str]]] = []

    def run(self, operation, documents, ref, params=None) -> None:
        self.calls.append((operation, tuple(item.name for item in documents), dict(params or {})))
        if self._behavior is not None:
            self._behavior(ref)


def build_use_case(tmp_path: Path, runner: StubRunner):
    storage = LocalFileStorage(tmp_path / "store")
    tasks = JsonFileTaskRepository(tmp_path / "tasks.json")
    use_case = OperationTaskUseCase(
        StubCatalog(), runner, storage, tasks, lambda: NOW, id_sequence("t1")
    )
    return use_case, storage, tasks


def test_operation_task_completes_with_capability_result_name(tmp_path):
    storage = LocalFileStorage(tmp_path / "store")

    def write_result(ref: BlobRef) -> None:
        storage.path_of_ref(ref).write_bytes(PDF_BYTES)

    runner = StubRunner(write_result)
    use_case, storage, tasks = build_use_case(tmp_path, runner)
    task_id = use_case.create(
        OperationType.MANAGE_PAGES,
        [source("a.pdf"), source("b.pdf")],
        {"action": "merge"},
    )

    pending = tasks.get(task_id)
    assert pending is not None and pending.status is TaskStatus.PENDING
    assert pending.operation is OperationType.MANAGE_PAGES
    assert pending.operation_params == {"action": "merge"}
    assert [item.name for item in pending.inputs] == ["a.pdf", "b.pdf"]
    assert pending.source.name == "a.pdf"

    use_case.execute(task_id)

    done = tasks.get(task_id)
    assert done is not None and done.status is TaskStatus.COMPLETED
    assert done.progress == 100
    assert done.result is not None and done.result.name == "managed.pdf"
    assert storage.exists(done.result)
    assert runner.calls == [(OperationType.MANAGE_PAGES, ("a.pdf", "b.pdf"), {"action": "merge"})]
    snapshot = QueryTasksUseCase(tasks, storage).execute([task_id])[0]
    assert snapshot.status == "completed"
    assert snapshot.result_name == "managed.pdf"
    assert snapshot.operation == "manage_pages"


def test_operation_task_cancelled_before_start_never_runs(tmp_path):
    runner = StubRunner()
    use_case, storage, tasks = build_use_case(tmp_path, runner)
    task_id = use_case.create(OperationType.MANAGE_PAGES, [source("a.pdf")], {"action": "merge"})

    task = tasks.get(task_id)
    assert task is not None
    expected = task.version
    task.request_cancel(NOW)
    tasks.update(task, expected_version=expected)

    use_case.execute(task_id)

    cancelled = tasks.get(task_id)
    assert cancelled is not None and cancelled.status is TaskStatus.FAILED
    assert cancelled.error_code == "task_cancelled"
    assert runner.calls == []
    ref = storage.allocate_result(task_id, FileFormat("pdf"))
    assert not storage.path_of_ref(ref).exists()


def test_operation_task_cancelled_during_run_releases_result(tmp_path):
    storage = LocalFileStorage(tmp_path / "store")

    def cancel_after_write(ref: BlobRef) -> None:
        storage.path_of_ref(ref).write_bytes(PDF_BYTES)
        raise TaskCancelledError("t1")

    runner = StubRunner(cancel_after_write)
    use_case, storage, tasks = build_use_case(tmp_path, runner)
    task_id = use_case.create(OperationType.MANAGE_PAGES, [source("a.pdf")], {"action": "merge"})

    use_case.execute(task_id)

    cancelled = tasks.get(task_id)
    assert cancelled is not None and cancelled.status is TaskStatus.FAILED
    assert cancelled.error_code == "task_cancelled"
    assert cancelled.result is None
    ref = storage.allocate_result(task_id, FileFormat("pdf"))
    assert not storage.path_of_ref(ref).exists()


def test_failed_operation_task_requeues_and_completes_on_retry(tmp_path):
    storage = LocalFileStorage(tmp_path / "store")
    attempts = {"value": 0}

    def flaky(ref: BlobRef) -> None:
        attempts["value"] += 1
        if attempts["value"] == 1:
            raise DomainError("模拟操作失败")
        storage.path_of_ref(ref).write_bytes(PDF_BYTES)

    runner = StubRunner(flaky)
    use_case, storage, tasks = build_use_case(tmp_path, runner)
    task_id = use_case.create(
        OperationType.MANAGE_PAGES, [source("a.pdf"), source("b.pdf")], {"action": "merge"}
    )
    use_case.execute(task_id)

    failed = tasks.get(task_id)
    assert failed is not None and failed.status is TaskStatus.FAILED
    assert failed.error_code == DomainError.code
    ref = storage.allocate_result(task_id, FileFormat("pdf"))
    assert not storage.path_of_ref(ref).exists()
    snapshot = QueryTasksUseCase(tasks, storage).execute([task_id])[0]
    assert snapshot.resumable is True

    resumed = ResumeTaskUseCase(tasks, storage, lambda: NOW + timedelta(minutes=1)).execute(task_id)
    assert resumed.status == "pending"
    assert resumed.operation == "manage_pages"

    use_case.execute(task_id)

    done = tasks.get(task_id)
    assert done is not None and done.status is TaskStatus.COMPLETED
    assert done.result is not None and done.result.name == "managed.pdf"


def test_resume_requires_every_operation_input(tmp_path):
    def always_fail(ref: BlobRef) -> None:
        raise DomainError("模拟操作失败")

    use_case, storage, tasks = build_use_case(tmp_path, StubRunner(always_fail))
    task_id = use_case.create(
        OperationType.MANAGE_PAGES, [source("a.pdf"), source("b.pdf")], {"action": "merge"}
    )
    use_case.execute(task_id)

    stored = tasks.get(task_id)
    assert stored is not None and stored.status is TaskStatus.FAILED
    storage.discard(stored.inputs[1])

    with pytest.raises(DomainError, match="过期"):
        ResumeTaskUseCase(tasks, storage, lambda: NOW).execute(task_id)


def test_delete_operation_task_discards_all_inputs(tmp_path):
    storage = LocalFileStorage(tmp_path / "store")

    def write_result(ref: BlobRef) -> None:
        storage.path_of_ref(ref).write_bytes(PDF_BYTES)

    use_case, storage, tasks = build_use_case(tmp_path, StubRunner(write_result))
    task_id = use_case.create(
        OperationType.MANAGE_PAGES, [source("a.pdf"), source("b.pdf")], {"action": "merge"}
    )
    use_case.execute(task_id)
    stored = tasks.get(task_id)
    assert stored is not None and stored.status is TaskStatus.COMPLETED
    assert all(storage.exists(document) for document in stored.inputs)

    assert DeleteTasksUseCase(tasks, storage).execute((task_id,)) == 1

    assert not any(storage.exists(document) for document in stored.inputs)
    assert tasks.get(task_id) is None


def test_operation_task_persists_operation_fields(tmp_path):
    repository = JsonFileTaskRepository(tmp_path / "tasks.json")
    documents = (
        Document("f1", "a.pdf", FileFormat("pdf"), 10),
        Document("f2", "b.pdf", FileFormat("pdf"), 20),
    )
    task = ConversionTask.create(
        "t1",
        documents[0],
        FileFormat("pdf"),
        NOW,
        operation=OperationType.MERGE_DOCUMENTS,
        operation_params={"mode": "merge"},
        inputs=documents,
    )
    repository.add(task)

    loaded = JsonFileTaskRepository(tmp_path / "tasks.json").get("t1")
    assert loaded is not None
    assert loaded.operation is OperationType.MERGE_DOCUMENTS
    assert loaded.operation_params == {"mode": "merge"}
    assert loaded.input_documents() == documents


def test_operation_route_submits_task_and_serves_result(tmp_path):
    """HTTP 端到端：POST /api/operations 立即返回 task_ids，结果经任务下载接口取回。"""
    first, second = tmp_path / "a.pdf", tmp_path / "b.pdf"
    make_pdf(first, "A")
    make_pdf(second, "B")
    app = create_app(settings_for(tmp_path))
    try:
        with TestClient(app, base_url="http://127.0.0.1") as client:
            response = client.post(
                "/api/operations",
                data={"operation": "manage_pages", "action": "merge"},
                files=[
                    ("files", ("a.pdf", first.read_bytes(), "application/pdf")),
                    ("files", ("b.pdf", second.read_bytes(), "application/pdf")),
                ],
            )
            assert response.status_code == 200
            task_id = response.json()["task_ids"][0]

            snapshots = client.get("/api/tasks", params={"ids": task_id}).json()
            assert snapshots[0]["status"] == "completed"
            assert snapshots[0]["operation"] == "manage_pages"
            assert snapshots[0]["result_name"] == "managed.pdf"

            download = client.get(f"/api/tasks/{task_id}/result")
            assert download.status_code == 200
            assert download.content.startswith(b"%PDF")
            assert "managed.pdf" in download.headers["content-disposition"]
    finally:
        app.state.container.close()


def test_http_image_edit_accepts_pdf_and_image_material(tmp_path):
    """换图/贴图/签名的第 2 个文件必须是图片素材，且能通过真实 HTTP 入口提交。"""
    import pymupdf

    pdf = tmp_path / "source.pdf"
    make_pdf(pdf, "hello")
    image = tmp_path / "stamp.png"
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 40), False)
    pixmap.set_rect(pixmap.irect, (200, 30, 30))
    pixmap.save(str(image))
    app = create_app(settings_for(tmp_path))
    try:
        with TestClient(app, base_url="http://127.0.0.1") as client:
            response = client.post(
                "/api/operations",
                data={
                    "operation": "pdf_edit_content",
                    "action": "insert_image",
                    "rect": "72,150,200,230",
                },
                files=[
                    ("files", ("source.pdf", pdf.read_bytes(), "application/pdf")),
                    ("files", ("stamp.png", image.read_bytes(), "image/png")),
                ],
            )
            assert response.status_code == 200, response.text
            task_id = response.json()["task_ids"][0]
            snapshot = client.get("/api/tasks", params={"ids": task_id}).json()[0]
            assert snapshot["status"] == "completed", snapshot
            download = client.get(f"/api/tasks/{task_id}/result")
            assert download.status_code == 200
            document = pymupdf.open(stream=download.content, filetype="pdf")
            try:
                assert document[0].get_images(full=True)
            finally:
                document.close()

            rejected = client.post(
                "/api/operations",
                data={"operation": "pdf_edit_content", "action": "insert_image"},
                files=[
                    ("files", ("source.pdf", pdf.read_bytes(), "application/pdf")),
                    ("files", ("second.pdf", pdf.read_bytes(), "application/pdf")),
                ],
            )
            assert rejected.status_code == 400
            assert "第 2 个文件" in rejected.json()["error"]["message"]
    finally:
        app.state.container.close()


def test_http_damaged_pdf_operation_error_hides_internal_storage_path(tmp_path):
    app = create_app(settings_for(tmp_path))
    try:
        with TestClient(app, base_url="http://127.0.0.1") as client:
            response = client.post(
                "/api/operations",
                data={"operation": "rotate_pdf", "angle": "90"},
                files=[
                    (
                        "files",
                        (
                            "损坏样本.pdf",
                            b"%PDF-1.4\nthis is not a valid pdf body",
                            "application/pdf",
                        ),
                    )
                ],
            )
            assert response.status_code == 200, response.text
            task_id = response.json()["task_ids"][0]
            snapshot = client.get("/api/tasks", params={"ids": task_id}).json()[0]
            assert snapshot["status"] == "failed"
            error = str(snapshot.get("error") or "")
            assert "损坏样本.pdf" in error
            assert "FileDataError" not in error
            assert "storage" not in error and "blobs" not in error
    finally:
        app.state.container.close()


def test_http_operation_reports_use_original_upload_names(tmp_path):
    import pymupdf

    annotated = tmp_path / "annotated.pdf"
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "hello")
    annot = page.add_highlight_annot(pymupdf.Rect(70, 60, 130, 90))
    annot.update()
    document.save(annotated)
    document.close()

    left = tmp_path / "left.pdf"
    make_pdf(left, "same")
    right = tmp_path / "right.pdf"
    make_pdf(right, "changed")

    app = create_app(settings_for(tmp_path))
    try:
        with TestClient(app, base_url="http://127.0.0.1") as client:
            response = client.post(
                "/api/operations",
                data={"operation": "pdf_annotations"},
                files=[("files", ("原始批注.pdf", annotated.read_bytes(), "application/pdf"))],
            )
            assert response.status_code == 200, response.text
            task_id = response.json()["task_ids"][0]
            download = client.get(f"/api/tasks/{task_id}/result")
            assert json.loads(download.content.decode("utf-8"))["source"] == "原始批注.pdf"

            response = client.post(
                "/api/operations",
                data={"operation": "pdf_compare", "mode": "diff"},
                files=[
                    ("files", ("甲稿.pdf", left.read_bytes(), "application/pdf")),
                    ("files", ("乙稿.pdf", right.read_bytes(), "application/pdf")),
                ],
            )
            assert response.status_code == 200, response.text
            task_id = response.json()["task_ids"][0]
            report = client.get(f"/api/tasks/{task_id}/result").content.decode("utf-8")
            assert "甲稿.pdf" in report and "乙稿.pdf" in report
            assert "storage" not in report and "blobs" not in report
    finally:
        app.state.container.close()
