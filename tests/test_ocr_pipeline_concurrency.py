"""OCR 流水线的并发收敛：CAS 冲突不是业务失败，取消优先。"""

from __future__ import annotations

import io

from convert_tool.application.dto import SourceContent
from convert_tool.application.use_cases.cancellation import CancelTaskUseCase
from convert_tool.application.use_cases.ocr_pipeline import OcrPipelineUseCase
from convert_tool.domain.exceptions import ConcurrentTaskUpdateError
from convert_tool.domain.value_objects import (
    DocumentAnalysis,
    FileFormat,
    OcrPage,
    OcrStatus,
    TaskStatus,
)
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from tests.conftest import NOW
from tests.fixtures.in_memory_task_repository import InMemoryTaskRepository


class StubAnalyzer:
    def __init__(self) -> None:
        self.calls = 0

    def analyze(self, document) -> DocumentAnalysis:
        self.calls += 1
        return DocumentAnalysis(page_count=1, text_pages=0, scanned_pages=1)


class StubEngine:
    def __init__(self, pages: tuple[OcrPage, ...] | None = None, error: Exception | None = None):
        self._pages = pages or (OcrPage(0, ("识别结果",)),)
        self._error = error
        self.recognize_calls = 0
        self.progress: list[tuple[int, int]] = []

    @property
    def status(self) -> OcrStatus:
        return OcrStatus("stub", True)

    def recognize(self, document, on_page=None) -> tuple[OcrPage, ...]:
        self.recognize_calls += 1
        for done in range(1, len(self._pages) + 1):
            if on_page is not None:
                on_page(done, len(self._pages))
            if self._error is not None:
                raise self._error
        return self._pages


class StubWriter:
    def __init__(self, storage: LocalFileStorage) -> None:
        self._storage = storage
        self.calls = 0

    def write(self, document, pages, ref, target) -> None:
        self.calls += 1
        self._storage.path_of_ref(ref).write_bytes(b"ocr-result")


class ConflictRepository(InMemoryTaskRepository):
    """每次带版本的写入都冲突。"""

    def update(self, task, expected_version=None):
        raise ConcurrentTaskUpdateError("模拟并发写入")


class ConflictOnceRepository(InMemoryTaskRepository):
    """第 `conflict_at` 次写入冲突，并像并发操作那样推进存储中的版本。

    `mark_cancelled` 为 True 时同时写入取消标记，模拟「取消请求恰好落在阶段提交的瞬间」。
    """

    def __init__(self, conflict_at: int = 1, mark_cancelled: bool = False) -> None:
        super().__init__()
        self._conflict_at = conflict_at
        self._mark_cancelled = mark_cancelled
        self._updates = 0

    def update(self, task, expected_version=None):
        self._updates += 1
        if self._updates == self._conflict_at:
            stored = self._items[task.id]
            stored.version += 1
            if self._mark_cancelled:
                stored.cancel_requested = True
            raise ConcurrentTaskUpdateError("模拟并发写入")
        super().update(task, expected_version)


def pdf_source() -> SourceContent:
    data = b"%PDF-1.4 sample"
    return SourceContent("a.pdf", io.BytesIO(data), len(data))


def build(tmp_path, tasks, engine):
    storage = LocalFileStorage(tmp_path / "blobs")
    analyzer = StubAnalyzer()
    writer = StubWriter(storage)
    pipeline = OcrPipelineUseCase(
        storage, tasks, analyzer, engine, writer, lambda: NOW, lambda: "task-1"
    )
    return pipeline, storage, analyzer, writer


def result_path(storage: LocalFileStorage):
    return storage.path_of_ref(storage.allocate_result("task-1", FileFormat("pdf")))


class ConflictDuringProgressRepository(InMemoryTaskRepository):
    """第 5–7 次写入连续冲突：恰好耗尽第一页进度上报的全部 CAS 重试。"""

    def __init__(self) -> None:
        super().__init__()
        self._updates = 0

    def update(self, task, expected_version=None):
        self._updates += 1
        if 5 <= self._updates <= 7:
            raise ConcurrentTaskUpdateError("模拟持续并发写入")
        super().update(task, expected_version)


def test_progress_commit_exhaustion_does_not_fail_task(tmp_path):
    tasks = ConflictDuringProgressRepository()
    pages = tuple(OcrPage(index, (f"第 {index} 页",)) for index in range(3))
    pipeline, storage, _, writer = build(tmp_path, tasks, StubEngine(pages=pages))
    task_id = pipeline.create([pdf_source()], FileFormat("pdf"))

    pipeline.execute(task_id)

    loaded = tasks.get(task_id)
    assert loaded.status is TaskStatus.COMPLETED
    assert loaded.error_code is None
    assert writer.calls == 1
    assert storage.exists(loaded.result)


def test_stage_commit_conflict_is_retried_not_failed(tmp_path):
    tasks = ConflictOnceRepository(conflict_at=1)
    pipeline, storage, _, writer = build(tmp_path, tasks, StubEngine())
    task_id = pipeline.create([pdf_source()], FileFormat("pdf"))

    pipeline.execute(task_id)

    loaded = tasks.get(task_id)
    assert loaded.status is TaskStatus.COMPLETED
    assert loaded.error_code is None
    assert writer.calls == 1
    assert storage.exists(loaded.result)


def test_convergence_retries_on_cas_conflict(tmp_path):
    # 第 1–4 次写入是启动与阶段提交；识别抛错后，第 5 次才是终态收敛。
    tasks = ConflictOnceRepository(conflict_at=5)
    pipeline, storage, _, _ = build(tmp_path, tasks, StubEngine(error=RuntimeError("ocr crashed")))
    task_id = pipeline.create([pdf_source()], FileFormat("pdf"))

    pipeline.execute(task_id)

    loaded = tasks.get(task_id)
    assert loaded.status is TaskStatus.FAILED
    assert loaded.error_code == "RuntimeError"
    assert "ocr crashed" in (loaded.error or "")
    assert not result_path(storage).exists()


def test_cancel_racing_stage_commit_converges_to_cancelled(tmp_path):
    tasks = ConflictOnceRepository(conflict_at=3, mark_cancelled=True)
    engine = StubEngine()
    pipeline, storage, _, writer = build(tmp_path, tasks, engine)
    task_id = pipeline.create([pdf_source()], FileFormat("pdf"))

    pipeline.execute(task_id)

    loaded = tasks.get(task_id)
    assert loaded.status is TaskStatus.FAILED
    assert loaded.error_code == "task_cancelled"
    assert "ConcurrentTaskUpdateError" not in (loaded.error or "")
    # 取消在「文本层检测」完成时生效：识别与写出都不应再执行。
    assert engine.recognize_calls == 0
    assert writer.calls == 0
    assert not result_path(storage).exists()


def test_persistent_conflicts_do_not_escape_background_task(tmp_path):
    tasks = ConflictRepository()
    pipeline, storage, _, _ = build(tmp_path, tasks, StubEngine())
    task_id = pipeline.create([pdf_source()], FileFormat("pdf"))

    pipeline.execute(task_id)

    # 启动态都没能落库：任务保持 PENDING，但不得向外抛异常，结果文件已回收。
    loaded = tasks.get(task_id)
    assert loaded.status is TaskStatus.PENDING
    assert not result_path(storage).exists()


class CancelDuringRecognition(StubEngine):
    """识别到第 `cancel_after_page` 页时发起取消，模拟用户在识别过程中点击取消。"""

    def __init__(self, tasks, cancel_after_page: int = 1) -> None:
        super().__init__(pages=tuple(OcrPage(index, (f"第 {index} 页",)) for index in range(4)))
        self._tasks = tasks
        self._cancel_after_page = cancel_after_page
        self.processed = 0

    def recognize(self, document, on_page=None) -> tuple[OcrPage, ...]:
        for index in range(len(self._pages)):
            self.processed += 1
            if on_page is not None:
                on_page(index + 1, len(self._pages))
            if index + 1 == self._cancel_after_page:
                CancelTaskUseCase(self._tasks, lambda: NOW).execute("task-1")
        return self._pages


def test_cancel_during_recognition_stops_remaining_pages(tmp_path):
    tasks = InMemoryTaskRepository()
    engine = CancelDuringRecognition(tasks, cancel_after_page=1)
    pipeline, storage, _, writer = build(tmp_path, tasks, engine)
    task_id = pipeline.create([pdf_source()], FileFormat("pdf"))

    pipeline.execute(task_id)

    loaded = tasks.get(task_id)
    assert loaded.status is TaskStatus.FAILED
    assert loaded.error_code == "task_cancelled"
    # 第 1 页识别后发起取消；第 2 页的页级回调探测到取消，剩余 2 页不再识别。
    assert engine.processed == 2
    assert writer.calls == 0
    assert not result_path(storage).exists()
    assert loaded.current_stage is None


def test_recognize_progress_is_persisted_per_page(tmp_path):
    tasks = InMemoryTaskRepository()
    observed: list[tuple[int, int]] = []

    class ObservingEngine(StubEngine):
        def recognize(self, document, on_page=None) -> tuple[OcrPage, ...]:
            for index in range(3):
                if on_page is not None:
                    on_page(index + 1, 3)
                task = tasks.get("task-1")
                stage = next(item for item in task.stages if item.name == "recognize")
                observed.append((task.progress, stage.progress))
            return self._pages

    pipeline, _, _, _ = build(
        tmp_path, tasks, ObservingEngine(pages=tuple(OcrPage(i) for i in range(3)))
    )
    task_id = pipeline.create([pdf_source()], FileFormat("pdf"))

    pipeline.execute(task_id)

    # 识别阶段（25% → 70%）按页推进，不再从 25% 直接跳到 70%。
    assert observed == [(39, 33), (54, 66), (70, 100)]
    assert tasks.get(task_id).status is TaskStatus.COMPLETED


def test_old_signature_engine_still_runs_without_page_progress(tmp_path):
    tasks = InMemoryTaskRepository()

    class LegacyEngine:
        @property
        def status(self) -> OcrStatus:
            return OcrStatus("legacy", True)

        def recognize(self, document) -> tuple[OcrPage, ...]:
            return (OcrPage(0, ("识别结果",)),)

    pipeline, _, _, writer = build(tmp_path, tasks, LegacyEngine())
    task_id = pipeline.create([pdf_source()], FileFormat("pdf"))

    pipeline.execute(task_id)

    assert tasks.get(task_id).status is TaskStatus.COMPLETED
    assert writer.calls == 1
