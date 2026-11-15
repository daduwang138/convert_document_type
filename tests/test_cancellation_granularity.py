from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from convert_tool.application.use_cases.cancellation import (
    CancelTaskUseCase,
    CancellationProbe,
)
from convert_tool.application.use_cases.conversion import ExecuteConversionUseCase
from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import TaskCancelledError
from convert_tool.domain.value_objects import (
    ConversionKey,
    Document,
    FileFormat,
    Quality,
    TaskStatus,
)
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.engine import LocalConversionRunner
from convert_tool.infrastructure.converters.registry import (
    ConversionRegistration,
    ConverterRegistry,
)
from convert_tool.infrastructure.persistence.in_memory_task_repository import (
    InMemoryTaskRepository,
)
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
KEY = ConversionKey(FileFormat("txt"), FileFormat("pdf"))


def pending_task() -> ConversionTask:
    return ConversionTask.create(
        "t1",
        Document("src", "a.txt", FileFormat("txt"), 1),
        FileFormat("pdf"),
        NOW,
    )


def new_task() -> ConversionTask:
    task = pending_task()
    task.start(NOW)
    return task


def registry_with(converter) -> ConverterRegistry:
    return ConverterRegistry(
        [
            ConversionRegistration(
                key=KEY,
                converter=converter,
                quality=Quality.HIGH,
                label="测试转换",
            )
        ]
    )


def test_context_abort_if_requested():
    context = ConversionContext(
        KEY, Path("a.txt"), Path("out.pdf"), should_abort=lambda: True
    )
    with pytest.raises(TaskCancelledError):
        context.abort_if_requested()


def test_context_without_probe_is_noop():
    ConversionContext(KEY, Path("a.txt"), Path("out.pdf")).abort_if_requested()


def test_probe_reads_latest_cancellation_state():
    tasks = InMemoryTaskRepository()
    tasks.add(new_task())
    probe = CancellationProbe(tasks)
    assert probe("t1") is False
    assert probe("missing") is False

    CancelTaskUseCase(tasks, lambda: NOW).execute("t1")
    assert probe("t1") is True


def test_runner_does_not_wrap_cancel_as_conversion_error(tmp_path):
    class AbortingConverter:
        def convert(self, context):
            context.abort_if_requested()

    storage = LocalFileStorage(tmp_path)
    tasks = InMemoryTaskRepository()
    task = new_task()
    tasks.add(task)
    CancelTaskUseCase(tasks, lambda: NOW).execute("t1")
    runner = LocalConversionRunner(
        storage, registry_with(AbortingConverter()), CancellationProbe(tasks)
    )

    with pytest.raises(TaskCancelledError):
        runner.run(task)


def test_page_cancel_converges_to_cancelled_terminal_state(tmp_path):
    class SelfCancellingConverter:
        def __init__(self, tasks):
            self._tasks = tasks

        def convert(self, context):
            stored = self._tasks.get("t1")
            expected = stored.version
            stored.request_cancel(NOW)
            self._tasks.update(stored, expected_version=expected)
            context.abort_if_requested()

    storage = LocalFileStorage(tmp_path)
    tasks = InMemoryTaskRepository()
    converter = SelfCancellingConverter(tasks)
    runner = LocalConversionRunner(
        storage, registry_with(converter), CancellationProbe(tasks)
    )
    tasks.add(pending_task())

    ExecuteConversionUseCase(tasks, runner, lambda: NOW).execute("t1")

    loaded = tasks.get("t1")
    assert loaded.status is TaskStatus.FAILED
    assert loaded.error_code == "task_cancelled"
    assert loaded.cancel_requested is False


def test_cancel_signal_is_a_registered_domain_error():
    assert TaskCancelledError.code == "task_cancelled"
    from convert_tool.application.use_cases.cancellation import TaskCancelledError as ReExported

    assert ReExported is TaskCancelledError
