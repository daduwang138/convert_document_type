"""转换进度上报：长任务必须有可见进度，而不是停在 5% 再跳 100%。"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from convert_tool.application.use_cases.conversion import (
    ExecuteConversionUseCase,
    _ProgressState,
)
from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.value_objects import Document, FileFormat
from convert_tool.infrastructure.persistence.sqlite_task_repository import SqliteTaskRepository


class ProgressRunner:
    """假执行器：按序上报若干进度点。"""

    def __init__(self, points: list[int]) -> None:
        self.points = points
        self.seen: list[int] = []

    def run(self, task, on_progress=None) -> Document:
        for point in self.points:
            if on_progress is not None:
                on_progress(point)
        self.seen = list(self.points)
        return Document(file_id=task.id, name="out.txt", format=FileFormat("txt"), size=1)


def _repo(tmp_path) -> SqliteTaskRepository:
    return SqliteTaskRepository(tmp_path / "tasks.sqlite3")


def _task(tmp_path, repo) -> ConversionTask:
    now = datetime.now(UTC)
    task = ConversionTask(
        id="t-progress",
        source=Document("s1", "a.txt", FileFormat("txt"), 5),
        target_format=FileFormat("txt"),
        created_at=now,
        updated_at=now,
    )
    repo.add(task)
    return task


def test_progress_is_persisted_during_run(tmp_path):
    """转换期间进度必须写进仓储（前端与 API 读的就是它）。"""
    repo = _repo(tmp_path)
    task = _task(tmp_path, repo)
    runner = ProgressRunner([10, 30, 60, 90])
    use_case = ExecuteConversionUseCase(repo, runner, lambda: datetime.now(UTC))

    use_case.execute(task.id)

    assert runner.seen == [10, 30, 60, 90]
    final = repo.get(task.id)
    assert final is not None
    assert final.progress == 100  # 完成后为 100


def test_progress_sink_maps_and_throttles(tmp_path):
    """转换器的 0–100 完成度映射到任务进度 20–95，并按变化量节流。"""
    repo = _repo(tmp_path)
    task = _task(tmp_path, repo)
    use_case = ExecuteConversionUseCase(repo, ProgressRunner([]), lambda: datetime.now(UTC))

    task.start(datetime.now(UTC))
    task.advance(20, datetime.now(UTC))
    state = _ProgressState(expected=task.version)
    sink = use_case._progress_sink(task, state)

    sink(50)  # 变化 50 ≥ 2 → 写库，映射为 20 + 37 = 57
    assert task.progress == 57

    sink(51)  # 变化 1 < 2 → 节流，不写库
    assert task.progress == 57

    stored = repo.get(task.id)
    assert stored is not None
    assert stored.progress == 57


def test_runner_without_progress_support_still_runs(tmp_path):
    """旧执行器实现（无 on_progress 参数）仍能正常执行，任务照常完成。"""

    class LegacyRunner:
        def run(self, task) -> Document:
            return Document(file_id=task.id, name="out.txt", format=FileFormat("txt"), size=1)

    repo = _repo(tmp_path)
    task = _task(tmp_path, repo)
    use_case = ExecuteConversionUseCase(repo, LegacyRunner(), lambda: datetime.now(UTC))

    use_case.execute(task.id)

    final = repo.get(task.id)
    assert final is not None
    assert final.status.value == "completed"


@pytest.mark.parametrize("target", ["txt", "md", "docx"])
def test_converter_reports_monotonic_progress(tmp_path, target):
    """各转换器都要上报单调递增的进度。"""
    import pymupdf

    from convert_tool.domain.value_objects import ConversionKey
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.factory import build_converter_registry

    source = tmp_path / "a.pdf"
    document = pymupdf.open()
    for index in range(12):
        page = document.new_page()
        page.insert_text((72, 72), f"page {index} content")
    document.save(str(source))
    document.close()

    seen: list[int] = []
    key = ConversionKey(FileFormat("pdf"), FileFormat(target))
    context = ConversionContext(
        key, source, tmp_path / f"out.{target}", report_progress=seen.append
    )
    build_converter_registry().resolve(key).convert(context)

    assert seen, f"{target} 未上报任何进度"
    assert seen == sorted(seen), f"{target} 进度非单调递增: {seen}"
    assert max(seen) >= 90, f"{target} 进度未接近完成: {max(seen)}"


def test_progress_sink_propagates_cancellation(tmp_path):
    """进度写库遇到并发取消时必须抛出取消，而不是被当作进度失败吞掉。"""
    from convert_tool.application.use_cases.cancellation import CancelTaskUseCase
    from convert_tool.domain.exceptions import TaskCancelledError

    repo = _repo(tmp_path)
    task = _task(tmp_path, repo)
    now = datetime.now(UTC)
    task.start(now)
    task.advance(20, now)
    state = _ProgressState(expected=task.version)
    use_case = ExecuteConversionUseCase(repo, ProgressRunner([]), lambda: now)
    sink = use_case._progress_sink(task, state)
    CancelTaskUseCase(repo, lambda: now).execute(task.id)

    with pytest.raises(TaskCancelledError):
        sink(50)


def test_cancellation_during_progress_marks_task_cancelled(tmp_path):
    """转换器上报进度时任务被取消：执行立即中止，任务进入 cancelled。"""
    from convert_tool.application.use_cases.cancellation import CancelTaskUseCase
    from convert_tool.domain.value_objects import TaskStatus

    repo = _repo(tmp_path)
    task = _task(tmp_path, repo)
    now = datetime.now(UTC)
    calls = {"progress": 0}

    class CancellingRunner:
        def run(self, task, on_progress=None) -> Document:
            CancelTaskUseCase(repo, lambda: now).execute(task.id)
            on_progress(40)
            calls["progress"] += 1
            return Document(file_id=task.id, name="out.txt", format=FileFormat("txt"), size=1)

    use_case = ExecuteConversionUseCase(repo, CancellingRunner(), lambda: now)
    use_case.execute(task.id)

    final = repo.get(task.id)
    assert final is not None
    assert final.status is TaskStatus.FAILED
    assert final.error_code == "task_cancelled"
    assert calls["progress"] == 0


def test_context_progress_checks_cancellation_before_next_page():
    from convert_tool.domain.exceptions import TaskCancelledError
    from convert_tool.domain.value_objects import ConversionKey
    from convert_tool.infrastructure.converters.contracts import ConversionContext

    flag = {"cancel": False}
    seen: list[int] = []
    context = ConversionContext(
        ConversionKey(FileFormat("pdf"), FileFormat("docx")),
        __import__("pathlib").Path("a.pdf"),
        __import__("pathlib").Path("out.docx"),
        should_abort=lambda: flag["cancel"],
        report_progress=seen.append,
    )
    context.progress(10)
    flag["cancel"] = True
    with pytest.raises(TaskCancelledError):
        context.progress(20)
    assert seen == [10]


def test_ocr_serial_loop_stops_after_cancel_callback(tmp_path, monkeypatch):
    from convert_tool.domain.exceptions import TaskCancelledError
    from convert_tool.domain.value_objects import Document
    from convert_tool.infrastructure.ocr import engines as ocr_engines

    calls = {"pages": 0}
    engine = ocr_engines.RapidOcrEngine(workers=1)
    document = Document("f", "a.pdf", FileFormat("pdf"), 1)
    monkeypatch.setattr(ocr_engines, "rapidocr_engine", lambda: object())
    monkeypatch.setattr(ocr_engines, "resolve_source", lambda _doc, _storage: tmp_path / "a.pdf")
    monkeypatch.setattr(ocr_engines, "page_count", lambda _doc, _storage: 5)

    def fake_recognize(path, index, inner):
        calls["pages"] += 1
        return ocr_engines.OcrPage(index, ("text",))

    monkeypatch.setattr(engine, "_recognize_page", fake_recognize)

    def on_page(done, total):
        raise TaskCancelledError("cancelled")

    with pytest.raises(TaskCancelledError):
        engine.recognize(document, on_page=on_page)
    assert calls["pages"] == 1


def test_pdf_chunk_serial_aborts_on_progress_cancellation(tmp_path):
    """PDF 切片串行路径在进度点取消后不继续下一块，也不合并半成品。"""
    import pymupdf

    from convert_tool.domain.exceptions import TaskCancelledError
    from convert_tool.domain.value_objects import ConversionKey, LayoutMode
    from convert_tool.infrastructure.converters import docx_chunks
    from convert_tool.infrastructure.converters import pdf as pdf_module
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.pdf import PdfToDocxConverter

    source = tmp_path / "big.pdf"
    document = pymupdf.open()
    document.new_page()
    document.save(str(source))
    document.close()

    slices = [tmp_path / "chunk1.pdf", tmp_path / "chunk2.pdf"]
    called: list[str] = []
    merged: list[bool] = []

    monkeypatch = pytest.MonkeyPatch()
    try:
        monkeypatch.setattr(PdfToDocxConverter, "convert", lambda self, _context: None)
        monkeypatch.setattr(PdfToDocxConverter, "_is_multi_column", lambda self, _path: False)
        monkeypatch.setattr(
            PdfToDocxConverter,
            "_rasterized_source",
            lambda self, path, output_dir=None: path,
        )
        monkeypatch.setattr(docx_chunks, "split_pdf", lambda _source, _root, _size: slices)
        monkeypatch.setattr(
            pdf_module,
            "_convert_slice",
            lambda slice_path, _part, _multi: called.append(slice_path),
        )
        monkeypatch.setattr(docx_chunks, "default_chunk_workers", lambda: 1)
        monkeypatch.setattr(docx_chunks, "merge_docx", lambda _parts, _target: merged.append(True))
        flag = {"abort": False}

        def on_progress(value: int) -> None:
            if value > 0:
                flag["abort"] = True

        context = ConversionContext(
            ConversionKey(FileFormat("pdf"), FileFormat("docx")),
            source,
            tmp_path / "out.docx",
            should_abort=lambda: flag["abort"],
            report_progress=on_progress,
            layout=LayoutMode.FLOW,
        )
        with pytest.raises(TaskCancelledError):
            PdfToDocxConverter()._convert_pdf2docx_chunked(context, 100)
        assert called == [str(slices[0])]
        assert merged == []
    finally:
        monkeypatch.undo()


def test_cancel_chunk_pool_terminates_processes_and_cancels_pending():
    from convert_tool.infrastructure.converters.pdf import PdfToDocxConverter

    events: list[str] = []

    class FakeFuture:
        def __init__(self, name: str) -> None:
            self.name = name

        def cancel(self) -> bool:
            events.append(f"cancel:{self.name}")
            return True

    class FakeProcess:
        def terminate(self) -> None:
            events.append("terminate")

    class FakePool:
        _processes = {"p1": FakeProcess()}

        def shutdown(self, **kwargs) -> None:
            events.append(f"shutdown:{kwargs.get('wait')}:{kwargs.get('cancel_futures')}")

    PdfToDocxConverter._cancel_chunk_pool(FakePool(), {FakeFuture("a"): 1, FakeFuture("b"): 2})
    assert events == ["cancel:a", "cancel:b", "terminate", "shutdown:False:True"]
