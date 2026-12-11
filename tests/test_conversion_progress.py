"""转换进度上报：长任务必须有可见进度，而不是停在 5% 再跳 100%。"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from convert_tool.application.use_cases.conversion import ExecuteConversionUseCase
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
    state = {"expected": task.version, "last": 0}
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
