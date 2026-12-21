"""OCR 流水线任务：显式任务类型、失败保留源文件并支持续传。"""

from __future__ import annotations

import io
from types import SimpleNamespace

from convert_tool.application.dto import SourceContent
from convert_tool.application.use_cases.ocr_pipeline import OcrPipelineUseCase
from convert_tool.application.use_cases.queries import QueryTasksUseCase
from convert_tool.application.use_cases.resume import ResumeTaskUseCase
from convert_tool.domain.value_objects import (
    DocumentAnalysis,
    FileFormat,
    OcrPage,
    OcrStatus,
    TaskKind,
    TaskStatus,
)
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from convert_tool.interfaces.http.routers import resume_task
from tests.conftest import NOW
from tests.fixtures.in_memory_task_repository import InMemoryTaskRepository


class FlakyAnalyzer:
    def __init__(self) -> None:
        self.fail = True

    def analyze(self, document) -> DocumentAnalysis:
        if self.fail:
            raise RuntimeError("模拟检测失败")
        return DocumentAnalysis(page_count=1, text_pages=1, scanned_pages=0)


class StubEngine:
    @property
    def status(self) -> OcrStatus:
        return OcrStatus("stub", True)

    def recognize(self, document, on_page=None) -> tuple[OcrPage, ...]:
        if on_page is not None:
            on_page(1, 1)
        return (OcrPage(0, ("识别文本",), ()),)


class StubWriter:
    def __init__(self, storage: LocalFileStorage) -> None:
        self._storage = storage

    def write(self, document, pages, ref, target_format) -> None:
        self._storage.path_of_ref(ref).write_text("ocr result", encoding="utf-8")


def source() -> SourceContent:
    data = b"%PDF-1.4 sample"
    return SourceContent("a.pdf", io.BytesIO(data), len(data))


def build(tmp_path):
    storage = LocalFileStorage(tmp_path / "blobs")
    tasks = InMemoryTaskRepository()
    analyzer = FlakyAnalyzer()
    pipeline = OcrPipelineUseCase(
        storage,
        tasks,
        analyzer,
        StubEngine(),
        StubWriter(storage),
        lambda: NOW,
        lambda: "task-1",
    )
    return pipeline, storage, tasks, analyzer


def test_failed_ocr_pipeline_keeps_source_and_can_resume(tmp_path):
    pipeline, storage, tasks, analyzer = build(tmp_path)
    task_id = pipeline.create([source()], FileFormat("pdf"))
    stored = tasks.get(task_id)
    assert stored is not None
    assert stored.kind is TaskKind.OCR_PIPELINE

    pipeline.execute(task_id)
    failed = tasks.get(task_id)
    assert failed is not None and failed.status is TaskStatus.FAILED
    assert storage.exists(failed.source)
    snapshot = QueryTasksUseCase(tasks, storage).execute([task_id])[0]
    assert snapshot.kind == "ocr_pipeline"
    assert snapshot.resumable is True

    analyzer.fail = False
    resumed = ResumeTaskUseCase(tasks, storage, lambda: NOW).execute(task_id)
    assert resumed.status == "pending"
    pipeline.execute(task_id)

    done = tasks.get(task_id)
    assert done is not None and done.status is TaskStatus.COMPLETED
    assert done.result is not None and storage.exists(done.result)
    assert not storage.exists(done.source)


class _BackgroundStub:
    def __init__(self) -> None:
        self.tasks: list = []

    def add_task(self, func, *args, **kwargs) -> None:
        self.tasks.append((func, args, kwargs))


def test_resume_route_dispatches_ocr_pipeline_task(tmp_path):
    pipeline, storage, tasks, analyzer = build(tmp_path)
    task_id = pipeline.create([source()], FileFormat("pdf"))
    pipeline.execute(task_id)

    calls: list[str] = []
    deferred: list = []
    executor = SimpleNamespace(
        active=0, deferred=lambda work, **options: deferred.append(work) or work
    )
    view = SimpleNamespace(
        resume_task=ResumeTaskUseCase(tasks, storage, lambda: NOW),
        ocr_pipeline=SimpleNamespace(execute=calls.append),
        run_batch=SimpleNamespace(
            execute_batch=lambda ids: (_ for _ in ()).throw(AssertionError("不应走转换批次"))
        ),
        executor=executor,
    )
    background = _BackgroundStub()

    snapshot = resume_task(task_id, background, view)

    assert snapshot.kind == "ocr_pipeline"
    assert len(background.tasks) == 1
    func, args, _ = background.tasks[0]
    func(*args)
    assert calls == [task_id]
    assert deferred


def test_task_kind_round_trips_through_serialization(tmp_path):
    from convert_tool.domain.entities import ConversionTask
    from convert_tool.infrastructure.persistence.serialization import (
        task_from_dict,
        task_to_dict,
    )

    task = ConversionTask.create(
        "t1",
        storage_doc(),
        FileFormat("txt"),
        NOW,
        kind=TaskKind.OCR_PIPELINE,
    )
    restored = task_from_dict(task_to_dict(task))
    assert restored.kind is TaskKind.OCR_PIPELINE

    legacy = task_to_dict(task)
    legacy.pop("kind")
    assert task_from_dict(legacy).kind is TaskKind.CONVERSION


def storage_doc():
    from convert_tool.domain.value_objects import Document

    return Document("src", "a.pdf", FileFormat("pdf"), 10)
