from __future__ import annotations

import io
from datetime import datetime, timezone
from pathlib import Path

import pytest

from convert_tool.application.dto import TaskSnapshot
from convert_tool.application.use_cases.queries import (
    BuildResultArchiveUseCase,
    LocateResultUseCase,
)
from convert_tool.config.settings import Settings
from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import StorageError, TaskNotFoundError
from convert_tool.domain.value_objects import (
    Document,
    FileFormat,
    StageStatus,
)
from convert_tool.infrastructure.persistence.in_memory_task_repository import (
    InMemoryTaskRepository,
)
from convert_tool.infrastructure.persistence.json_task_repository import (
    JsonFileTaskRepository,
)
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from convert_tool.interfaces.http.container import Container
from convert_tool.interfaces.http.routers import list_transformations
from convert_tool.interfaces.http.schemas import TaskResponse

from .conftest import FakeStorage

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
PLAN = (("ocr", "文字识别"), ("layout", "版面分析"), ("write", "结果写出"))


def settings_for(tmp_path: Path) -> Settings:
    return Settings(
        storage_dir=tmp_path / "storage",
        web_dir=tmp_path / "web",
        open_browser=False,
    )


def task(task_id: str) -> ConversionTask:
    return ConversionTask.create(
        task_id,
        Document("src", "a.txt", FileFormat("txt"), 1),
        FileFormat("docx"),
        NOW,
    )


def completed_task(task_id: str, result_id: str) -> ConversionTask:
    current = task(task_id)
    current.start(NOW)
    current.complete(Document(result_id, "a.docx", FileFormat("docx"), 8), NOW)
    return current


def test_stage_lifecycle():
    current = task("t1")
    current.set_stages(PLAN, NOW)
    current.start(NOW)

    current.begin_stage("ocr", NOW)
    current.advance_stage("ocr", 40, NOW)
    current.complete_stage("ocr", NOW)
    current.fail_stage("layout", "版面模型不可用", NOW)

    stages = {stage.name: stage for stage in current.stages}
    assert stages["ocr"].status is StageStatus.COMPLETED
    assert stages["ocr"].progress == 100
    assert stages["layout"].status is StageStatus.FAILED
    assert stages["layout"].message == "版面模型不可用"
    assert stages["write"].status is StageStatus.PENDING
    assert current.current_stage == "layout"


def test_artifacts_and_cancel_token():
    current = task("t1")
    current.add_artifact(Document("a1", "page-1.txt", FileFormat("txt"), 5), NOW)
    current.add_artifact(Document("a2", "page-2.txt", FileFormat("txt"), 5), NOW)
    current.request_cancel(NOW)

    assert [item.name for item in current.artifacts] == ["page-1.txt", "page-2.txt"]
    assert current.cancel_requested is True


def test_task_snapshot_exposes_stages():
    current = task("t1")
    current.set_stages(PLAN, NOW)
    current.start(NOW)
    current.begin_stage("ocr", NOW)
    current.advance_stage("ocr", 35, NOW)

    snapshot = TaskSnapshot.from_task(current)
    assert snapshot.current_stage == "ocr"
    assert snapshot.stages[0].progress == 35
    assert snapshot.cancel_requested is False

    response = TaskResponse.from_snapshot(snapshot)
    assert response.stages[0].name == "ocr"
    assert response.stages[0].progress == 35
    assert response.artifact_names == []


def test_stage_state_survives_persistence(tmp_path):
    path = tmp_path / "tasks.json"
    repository = JsonFileTaskRepository(path)
    current = task("t1")
    current.set_stages(PLAN, NOW)
    current.start(NOW)
    current.begin_stage("ocr", NOW)
    current.advance_stage("ocr", 60, NOW)
    current.add_artifact(Document("a1", "page.txt", FileFormat("txt"), 5), NOW)
    current.request_cancel(NOW)
    repository.add(current)

    loaded = JsonFileTaskRepository(path).get("t1")

    assert loaded.current_stage == "ocr"
    assert loaded.stages[0].status is StageStatus.RUNNING
    assert loaded.stages[0].progress == 60
    assert loaded.cancel_requested is True
    assert loaded.artifacts[0].name == "page.txt"


def test_transformations_endpoint_merges_capabilities(tmp_path):
    container = Container(settings_for(tmp_path))
    try:
        items = list_transformations(container)
        assert {item.kind for item in items} == {
            "conversion", "operation", "ocr", "understanding"
        }
        conversions = [item for item in items if item.kind == "conversion"]
        operations = [item for item in items if item.kind == "operation"]
        ocr = [item for item in items if item.kind == "ocr"]
        understanding = [item for item in items if item.kind == "understanding"]
        assert len(items) == (
            len(conversions) + len(operations) + len(ocr) + len(understanding)
        )
        assert conversions and operations and len(ocr) == 1
        assert ocr[0].identifier == "ocr"
        identifiers = {item.identifier for item in conversions}
        assert {"pdf->xlsx", "pdf->docx", "txt->docx", "xlsx->csv"} <= identifiers
        assert any(item.identifier == "merge_pdf" for item in operations)
        assert all(item.quality for item in operations)
    finally:
        container.close()


class RecordingWriter:
    def __init__(self) -> None:
        self.received: list[Document] = []

    def write(self, documents):
        self.received = list(documents)
        return io.BytesIO(b"PK"), "out.zip"


def test_archive_use_case_only_orchestrates():
    tasks = InMemoryTaskRepository()
    tasks.add(completed_task("t1", "r1"))
    writer = RecordingWriter()

    stream, filename = BuildResultArchiveUseCase(tasks, writer).execute(["t1"])

    assert filename == "out.zip"
    assert stream.read() == b"PK"
    assert [item.name for item in writer.received] == ["a.docx"]


def test_locate_result_uses_storage_existence_check():
    storage = FakeStorage()
    tasks = InMemoryTaskRepository()
    tasks.add(completed_task("t1", "r1"))

    with pytest.raises(TaskNotFoundError, match="结果文件已失效"):
        LocateResultUseCase(tasks, storage).execute("t1")


def test_validate_and_release_result(tmp_path):
    from convert_tool.domain.value_objects import BlobRef

    storage = LocalFileStorage(tmp_path / "blobs")
    empty_ref = BlobRef("empty.pdf")
    storage.path_of_ref(empty_ref).write_bytes(b"")
    with pytest.raises(StorageError):
        storage.validate_result(empty_ref)

    produced_ref = BlobRef("produced.pdf")
    produced = storage.path_of_ref(produced_ref)
    produced.write_bytes(b"%PDF-1.4")
    storage.validate_result(produced_ref)
    storage.release_result(produced_ref)
    assert not produced.exists()
    storage.release_result(produced_ref)
