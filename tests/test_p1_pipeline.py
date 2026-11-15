from __future__ import annotations

import io
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import BackgroundTasks, UploadFile

import convert_tool.infrastructure.ocr.engines as engines_module
import convert_tool.infrastructure.ocr.factory as factory_module
from convert_tool.application.dto import SourceContent
from convert_tool.application.use_cases.ocr_pipeline import (
    STAGE_PLAN,
    OcrPipelineUseCase,
)
from convert_tool.application.use_cases.queries import QueryTasksUseCase
from convert_tool.config.settings import Settings
from convert_tool.domain.exceptions import OcrUnavailableError
from convert_tool.domain.value_objects import (
    FileFormat,
    OcrPage,
    OcrStatus,
    StageStatus,
    TaskStatus,
)
from convert_tool.infrastructure.analysis.pdf_analysis import PyMuPdfDocumentAnalyzer
from convert_tool.infrastructure.ocr.engines import (
    TesseractOcrEngine,
    UnavailableOcrEngine,
    _pymupdf,
)
from convert_tool.infrastructure.ocr.factory import build_ocr_engine
from convert_tool.infrastructure.ocr.writer import PyMuPdfSearchableWriter
from tests.fixtures.ocr_stub import disable_windows_ocr
from convert_tool.infrastructure.persistence.json_task_repository import (
    JsonFileTaskRepository,
)
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from convert_tool.interfaces.http.container import Container
from convert_tool.interfaces.http.routers import create_ocr_pipeline

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def settings_for(tmp_path: Path) -> Settings:
    return Settings(
        storage_dir=tmp_path / "storage",
        web_dir=tmp_path / "web",
        open_browser=False,
    )


def make_image_pdf(path: Path, tmp_path: Path) -> None:
    pytest.importorskip("PIL")
    from PIL import Image

    image_path = tmp_path / "scan.png"
    Image.new("RGB", (40, 40), "white").save(image_path)
    pymupdf = _pymupdf()
    document = pymupdf.open()
    page = document.new_page()
    page.insert_image(page.rect, filename=str(image_path))
    document.save(path)
    document.close()


def source(path: Path) -> SourceContent:
    return SourceContent(
        name=path.name,
        stream=io.BytesIO(path.read_bytes()),
        size=path.stat().st_size,
    )


class FakeOcrEngine:
    def __init__(self, pages: tuple[OcrPage, ...] | None = None) -> None:
        self._pages = pages or (OcrPage(0, ("识别结果", "second line")),)
        self._status = OcrStatus(engine="fake", available=True)

    @property
    def status(self) -> OcrStatus:
        return self._status

    def recognize(self, source_path: Path) -> tuple[OcrPage, ...]:
        return self._pages


class ExplodingOcrEngine(FakeOcrEngine):
    def recognize(self, source_path: Path) -> tuple[OcrPage, ...]:
        raise RuntimeError("ocr crashed")


def build_use_case(tmp_path: Path, engine):
    storage = LocalFileStorage(tmp_path / "blobs")
    tasks = JsonFileTaskRepository(tmp_path / "tasks.json")
    use_case = OcrPipelineUseCase(
        storage,
        tasks,
        PyMuPdfDocumentAnalyzer(storage),
        engine,
        PyMuPdfSearchableWriter(storage),
        lambda: NOW,
        lambda: "task-fixed",
    )
    return use_case, tasks, storage


def test_tesseract_engine_parses_recognized_lines(tmp_path, monkeypatch):
    monkeypatch.setattr(
        engines_module,
        "render_pages",
        lambda source, storage=None, zoom=2.0: [b"fake-png"],
    )

    def fake_run(command, **kwargs):
        assert command[-2:] == ["-l", "chi_sim+eng"]
        return subprocess.CompletedProcess(
            command, 0, stdout="你好\nWorld\n", stderr=""
        )

    monkeypatch.setattr(engines_module.subprocess, "run", fake_run)
    engine = TesseractOcrEngine("tesseract", ("chi_sim", "eng"))

    pages = engine.recognize(tmp_path / "a.pdf")

    assert pages[0].lines == ("你好", "World")


def test_factory_prefers_tesseract_when_rapidocr_missing(monkeypatch):
    original_import = factory_module.importlib.import_module

    def failing_import(name):
        if name == "rapidocr_onnxruntime":
            raise ImportError("mocked")
        return original_import(name)

    monkeypatch.setattr(factory_module.importlib, "import_module", failing_import)
    monkeypatch.setattr(
        factory_module.shutil,
        "which",
        lambda name: "C:/tesseract.exe" if name == "tesseract" else None,
    )
    monkeypatch.setattr(
        factory_module, "_tesseract_languages", lambda exe: ("chi_sim", "eng")
    )

    engine = build_ocr_engine()

    assert isinstance(engine, TesseractOcrEngine)
    assert engine.status.engine == "tesseract"
    assert engine.status.available is True


def test_factory_falls_back_to_unavailable(monkeypatch):
    original_import = factory_module.importlib.import_module

    def failing_import(name):
        if name == "rapidocr_onnxruntime":
            raise ImportError("mocked")
        return original_import(name)

    monkeypatch.setattr(factory_module.importlib, "import_module", failing_import)
    monkeypatch.setattr(factory_module.shutil, "which", lambda name: None)
    disable_windows_ocr(monkeypatch, factory_module)

    engine = build_ocr_engine()

    assert isinstance(engine, UnavailableOcrEngine)
    assert engine.status.available is False
    assert "Tesseract" in engine.status.reason


def test_pipeline_creates_staged_task(tmp_path):
    pdf = tmp_path / "scan.pdf"
    make_image_pdf(pdf, tmp_path)
    use_case, tasks, _ = build_use_case(tmp_path, FakeOcrEngine())

    task_id = use_case.create([source(pdf)], FileFormat("pdf"))
    task = tasks.get(task_id)

    assert task_id == "task-fixed"
    assert task.status is TaskStatus.PENDING
    assert len(task.stages) == len(STAGE_PLAN) == 3
    assert all(stage.status is StageStatus.PENDING for stage in task.stages)


def test_pipeline_executes_all_stages(tmp_path):
    pdf = tmp_path / "scan.pdf"
    make_image_pdf(pdf, tmp_path)
    use_case, tasks, storage = build_use_case(tmp_path, FakeOcrEngine())

    task_id = use_case.create([source(pdf)], FileFormat("pdf"))
    use_case.execute(task_id)
    task = tasks.get(task_id)

    assert task.status is TaskStatus.COMPLETED
    assert task.progress == 100
    assert all(stage.status is StageStatus.COMPLETED for stage in task.stages)
    assert task.current_stage == "write"
    assert task.result.name == "ocr_result.pdf"
    assert task.artifacts[0].name == "ocr_result.pdf"
    assert storage.exists(task.result)

    document = _pymupdf().open(storage.path_of(task.result))
    try:
        assert "识别结果" in document[0].get_text("text")
    finally:
        document.close()

    snapshot = QueryTasksUseCase(tasks).execute([task_id])[0]
    assert len(snapshot.stages) == 3
    assert snapshot.current_stage == "write"
    assert list(snapshot.artifact_names) == ["ocr_result.pdf"]


def test_pipeline_marks_failed_and_cleans_result(tmp_path):
    pdf = tmp_path / "scan.pdf"
    make_image_pdf(pdf, tmp_path)
    use_case, tasks, storage = build_use_case(tmp_path, ExplodingOcrEngine())

    task_id = use_case.create([source(pdf)], FileFormat("pdf"))
    use_case.execute(task_id)
    task = tasks.get(task_id)

    assert task.status is TaskStatus.FAILED
    assert "ocr crashed" in task.error
    result_path = storage.path_of_ref(
        storage.allocate_result(task_id, FileFormat("pdf"))
    )
    assert not result_path.exists()


def test_pipeline_rejects_when_engine_unavailable(tmp_path):
    pdf = tmp_path / "scan.pdf"
    make_image_pdf(pdf, tmp_path)
    use_case, _, _ = build_use_case(
        tmp_path, UnavailableOcrEngine("无可用运行时")
    )

    with pytest.raises(OcrUnavailableError, match="无可用运行时"):
        use_case.create([source(pdf)], FileFormat("pdf"))


class RecordingPipeline:
    def __init__(self) -> None:
        self.created = None
        self.executed: list[str] = []

    def create(self, sources, target):
        self.created = (len(sources), target.value)
        return "task-1"

    def execute(self, task_id: str) -> None:
        self.executed.append(task_id)


def test_pipeline_endpoint_registers_background_task(tmp_path):
    container = Container(settings_for(tmp_path))
    stub = RecordingPipeline()
    container.ocr_pipeline = stub
    try:
        upload = UploadFile(
            file=io.BytesIO(b"%PDF-1.4"), filename="a.pdf", size=9
        )
        background = BackgroundTasks()
        response = create_ocr_pipeline(background, container, [upload], "txt")
        for pending in background.tasks:
            pending.func(*pending.args, **pending.kwargs)
        assert response.task_ids == ["task-1"]
        assert stub.created == (1, "txt")
        assert stub.executed == ["task-1"]
    finally:
        container.close()
