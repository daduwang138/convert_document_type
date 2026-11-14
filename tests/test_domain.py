from __future__ import annotations

import pytest

from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import InvalidTaskStateError, UnsupportedFormatError
from convert_tool.domain.value_objects import Document, FileFormat, TaskStatus


def test_file_format_normalizes_aliases_and_case():
    assert FileFormat("JPEG") == FileFormat("jpg")
    assert FileFormat(".Markdown") == FileFormat("md")
    assert FileFormat("pdf").extension == ".pdf"


def test_file_format_from_windows_path():
    assert FileFormat.from_filename(r"C:\docs\report.DOCX") == FileFormat("docx")


@pytest.mark.parametrize("value", ["", ".", "pdf!", "a/b"])
def test_file_format_rejects_invalid_values(value):
    with pytest.raises(UnsupportedFormatError):
        FileFormat(value)


def test_task_lifecycle(clock):
    source = Document("src-1", "report.pdf", FileFormat("pdf"), 100)
    task = ConversionTask.create("task-1", source, FileFormat("docx"), clock())
    assert task.status is TaskStatus.PENDING

    task.start(clock())
    task.advance(60, clock())
    task.advance(20, clock())
    assert task.progress == 60

    result = Document("task-1", "report.docx", FileFormat("docx"), 80)
    task.complete(result, clock())
    assert task.status is TaskStatus.COMPLETED
    assert task.progress == 100
    assert task.result == result


def test_task_rejects_illegal_transition(clock):
    source = Document("src-1", "a.txt", FileFormat("txt"), 1)
    task = ConversionTask.create("task-1", source, FileFormat("docx"), clock())
    with pytest.raises(InvalidTaskStateError):
        task.complete(Document("task-1", "a.docx", FileFormat("docx"), 1), clock())


def test_failed_task_is_terminal(clock):
    source = Document("src-1", "a.txt", FileFormat("txt"), 1)
    task = ConversionTask.create("task-1", source, FileFormat("docx"), clock())
    task.start(clock())
    task.fail("转换失败", clock())
    assert task.status is TaskStatus.FAILED
    with pytest.raises(InvalidTaskStateError):
        task.fail("再次失败", clock())
