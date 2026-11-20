"""MFQ · MD：任务状态机的模型驱动用例（设计节点见 docs/TEST_DESIGN.md §2.1）。"""

from __future__ import annotations

import pytest

from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import InvalidTaskStateError
from convert_tool.domain.value_objects import Document, FileFormat, StageStatus, TaskStatus
from tests.conftest import NOW


def pending(task_id: str = "t1") -> ConversionTask:
    return ConversionTask.create(
        task_id,
        Document("src", "a.txt", FileFormat("txt"), 1),
        FileFormat("pdf"),
        NOW,
    )


def result(task_id: str = "t1") -> Document:
    return Document(task_id, "a.pdf", FileFormat("pdf"), 10)


def running(task_id: str = "t1") -> ConversionTask:
    task = pending(task_id)
    task.start(NOW)
    return task


def terminal(kind: TaskStatus, task_id: str = "t1") -> ConversionTask:
    task = running(task_id)
    if kind is TaskStatus.COMPLETED:
        task.complete(result(task_id), NOW)
    elif kind is TaskStatus.FAILED:
        task.fail("boom", NOW)
    else:
        task.complete(result(task_id), NOW)
        task.expire_result(NOW)
    return task


def test_md07_interrupt_marks_running_failed_and_fails_active_stages():
    task = running()
    task.set_stages((("detect", "检测"), ("write", "写出")), NOW)
    task.begin_stage("detect", NOW)
    version = task.version

    task.interrupt("服务重启", NOW)

    assert task.status is TaskStatus.FAILED
    assert task.error_code == "task_interrupted"
    assert task.current_stage is None
    assert all(stage.status is StageStatus.FAILED for stage in task.stages)
    assert task.version == version + 1


def test_md10_expire_result_keeps_updated_at_for_retention():
    task = terminal(TaskStatus.COMPLETED)
    original_updated = task.updated_at

    assert task.expire_result(NOW) is True
    assert task.status is TaskStatus.EXPIRED
    assert task.result is None
    assert task.error_code == "result_expired"
    assert task.updated_at == original_updated


@pytest.mark.parametrize(
    "kind",
    [TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.EXPIRED],
    ids=["completed", "failed", "expired"],
)
def test_md11_fail_never_overwrites_terminal(kind):
    task = terminal(kind)
    snapshot = (task.status, task.error, task.error_code, task.version)

    with pytest.raises(InvalidTaskStateError):
        task.fail("覆盖尝试", NOW)

    assert (task.status, task.error, task.error_code, task.version) == snapshot


@pytest.mark.parametrize(
    "kind",
    [TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.EXPIRED],
    ids=["completed", "failed", "expired"],
)
def test_md11_interrupt_is_noop_on_terminal(kind):
    task = terminal(kind)
    snapshot = (task.status, task.error, task.error_code, task.version)

    task.interrupt("重启", NOW)

    assert (task.status, task.error, task.error_code, task.version) == snapshot


def test_md11_expire_result_only_applies_to_completed():
    for kind in (TaskStatus.PENDING, TaskStatus.RUNNING, TaskStatus.FAILED, TaskStatus.EXPIRED):
        task = (
            pending()
            if kind is TaskStatus.PENDING
            else running()
            if kind is TaskStatus.RUNNING
            else terminal(kind)
        )
        assert task.expire_result(NOW) is False


def test_md05_cancel_does_not_change_status_but_bumps_version():
    task = running()
    version = task.version

    task.request_cancel(NOW)

    assert task.status is TaskStatus.RUNNING
    assert task.cancel_requested is True
    assert task.version == version + 1
