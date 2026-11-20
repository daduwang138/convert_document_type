from __future__ import annotations

import io
import subprocess
import zipfile
from pathlib import Path

import pytest

import convert_tool.infrastructure.converters.factory as factory
from convert_tool.application.dto import SourceContent
from convert_tool.application.use_cases.conversion import (
    CreateConversionBatchUseCase,
    ExecuteConversionUseCase,
)
from convert_tool.application.use_cases.queries import (
    BuildResultArchiveUseCase,
    QueryTasksUseCase,
)
from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.services import ConversionPolicy
from convert_tool.domain.value_objects import (
    ConversionKey,
    Document,
    FileFormat,
    TaskStatus,
)
from convert_tool.infrastructure.archiving import ZipArchiveWriter
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.image import ImageToPdfConverter
from convert_tool.infrastructure.converters.pdf import PdfToImageConverter
from convert_tool.infrastructure.converters.spreadsheet import CsvToXlsxConverter
from convert_tool.infrastructure.converters.text import (
    DocxToTextConverter,
    TextToDocxConverter,
)
from convert_tool.infrastructure.external import libreoffice as libreoffice_module
from convert_tool.infrastructure.external.libreoffice import LibreOfficeRunner
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from tests.conftest import NOW
from tests.fixtures.in_memory_task_repository import (
    InMemoryTaskRepository,
)

from .conftest import FakeCatalog, FakeRunner, FakeStorage, capability


def context(
    source: Path, source_format: str, target: Path, target_format: str
) -> ConversionContext:
    return ConversionContext(
        key=ConversionKey(FileFormat(source_format), FileFormat(target_format)),
        source_path=source,
        target_path=target,
    )


def source(name: str, content: bytes = b"hello") -> SourceContent:
    return SourceContent(name=name, stream=io.BytesIO(content), size=len(content))


def completed_task(task_id: str, result_name: str, file_id: str) -> ConversionTask:
    task = ConversionTask.create(
        task_id,
        Document("src", "a.txt", FileFormat("txt"), 1),
        FileFormat("docx"),
        NOW,
    )
    task.start(NOW)
    task.complete(Document(file_id, result_name, FileFormat("docx"), 8), NOW)
    return task


def test_csv_formula_is_inert(tmp_path):
    pytest.importorskip("openpyxl")
    from openpyxl import load_workbook

    csv_path = tmp_path / "inject.csv"
    csv_path.write_text("=1+1,hello\n", encoding="utf-8")
    xlsx_path = tmp_path / "inject.xlsx"
    CsvToXlsxConverter().convert(context(csv_path, "csv", xlsx_path, "xlsx"))

    workbook = load_workbook(xlsx_path)
    try:
        cell = workbook.active["A1"]
        assert cell.data_type == "s"
        assert cell.value == "=1+1"
    finally:
        workbook.close()


def test_text_with_control_char_is_sanitized(tmp_path):
    pytest.importorskip("docx")
    text_path = tmp_path / "control.txt"
    text_path.write_text("hello\x00world", encoding="utf-8")
    docx_path = tmp_path / "control.docx"
    TextToDocxConverter().convert(context(text_path, "txt", docx_path, "docx"))
    assert docx_path.read_bytes()[:2] == b"PK"

    output = tmp_path / "control-out.txt"
    DocxToTextConverter().convert(context(docx_path, "docx", output, "txt"))
    assert "helloworld" in output.read_text(encoding="utf-8")


def test_pdf_image_capability_requires_pillow(monkeypatch):
    import convert_tool.infrastructure.probers as probers

    original = probers.module_available
    monkeypatch.setattr(
        probers,
        "module_available",
        lambda name: False if name == "PIL" else original(name),
    )
    registry = factory.build_converter_registry(libreoffice_path=None)
    for target in ("png", "tiff"):
        found = registry.find(ConversionKey(FileFormat("pdf"), FileFormat(target)))
        assert found is not None
        assert found.available is False
        assert "Pillow" in found.reason

    monkeypatch.setattr(probers, "module_available", original)
    registry.refresh()
    restored = registry.find(ConversionKey(FileFormat("pdf"), FileFormat("png")))
    assert restored.available is True


def test_multiframe_image_keeps_all_pages(tmp_path):
    pytest.importorskip("PIL")
    pymupdf = pytest.importorskip("pymupdf")
    from PIL import Image

    image_path = tmp_path / "multi.tiff"
    first = Image.new("RGB", (20, 20), "red")
    second = Image.new("RGB", (20, 20), "blue")
    first.save(image_path, format="TIFF", save_all=True, append_images=[second])
    pdf_path = tmp_path / "multi.pdf"
    ImageToPdfConverter().convert(context(image_path, "tiff", pdf_path, "pdf"))

    document = pymupdf.open(pdf_path)
    try:
        assert document.page_count == 2
    finally:
        document.close()


def test_store_upload_resets_cursor(tmp_path):
    storage = LocalFileStorage(tmp_path / "store")
    stream = io.BytesIO(b"abcdef")
    stream.seek(3)
    document = storage.store_upload("a.txt", stream)
    assert storage.read_bytes(document) == b"abcdef"


def test_pdf_to_png_renders_every_page_and_packs_zip(tmp_path, monkeypatch):
    """PNG 输出覆盖全部页面：单页得 PNG，多页自动打包 ZIP。"""
    pytest.importorskip("PIL")
    pymupdf = pytest.importorskip("pymupdf")
    import zipfile

    pdf_path = tmp_path / "three.pdf"
    document = pymupdf.open()
    for index in range(3):
        page = document.new_page()
        page.insert_text((72, 72), f"page {index + 1}")
    document.save(pdf_path)
    document.close()

    png_path = tmp_path / "three.png"
    original_get_pixmap = pymupdf.Page.get_pixmap
    counter = {"calls": 0}

    def counting(self, *args, **kwargs):
        counter["calls"] += 1
        return original_get_pixmap(self, *args, **kwargs)

    monkeypatch.setattr(pymupdf.Page, "get_pixmap", counting)
    PdfToImageConverter().convert(context(pdf_path, "pdf", png_path, "png"))

    assert counter["calls"] == 3  # 每页都渲染
    with zipfile.ZipFile(png_path) as archive:
        assert archive.namelist() == ["page_001.png", "page_002.png", "page_003.png"]


def test_libreoffice_isolates_user_profile(tmp_path, monkeypatch):
    runner = LibreOfficeRunner.__new__(LibreOfficeRunner)
    runner.executable = "soffice"
    captured = {}

    def fake_run(command, **kwargs):
        captured["command"] = command
        outdir = Path(command[command.index("--outdir") + 1])
        (outdir / "input.pdf").write_bytes(b"%PDF-1.4")
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr(libreoffice_module.subprocess, "run", fake_run)
    source_path = tmp_path / "input.docx"
    source_path.write_bytes(b"placeholder")
    target_path = tmp_path / "result.pdf"

    runner.convert_to(source_path, target_path, FileFormat("pdf"))

    assert any(arg.startswith("-env:UserInstallation=") for arg in captured["command"])
    assert target_path.read_bytes().startswith(b"%PDF")


def test_query_tasks_with_explicit_empty_ids():
    tasks = InMemoryTaskRepository()
    tasks.add(
        ConversionTask.create(
            "a",
            Document("src", "a.txt", FileFormat("txt"), 1),
            FileFormat("docx"),
            NOW,
        )
    )
    assert QueryTasksUseCase(tasks).execute([]) == ()
    assert len(QueryTasksUseCase(tasks).execute()) == 1


def test_archive_names_are_unique():
    storage, tasks = FakeStorage(), InMemoryTaskRepository()
    names = ["a.docx", "a.docx", "a(1).docx"]
    for index, name in enumerate(names, start=1):
        file_id = f"r{index}"
        storage.blobs[file_id] = f"payload{index}".encode()
        tasks.add(completed_task(f"t{index}", name, file_id))

    stream, _ = BuildResultArchiveUseCase(tasks, ZipArchiveWriter(storage)).execute(
        ["t1", "t2", "t3"]
    )
    with zipfile.ZipFile(stream) as archive:
        entries = archive.namelist()
    stream.close()
    assert len(entries) == 3
    assert len(set(entries)) == 3


def test_batch_rolls_back_on_store_failure(clock, ids):
    storage = FakeStorage(fail_at=2)
    tasks = InMemoryTaskRepository()
    use_case = CreateConversionBatchUseCase(
        ConversionPolicy(FakeCatalog([capability("txt", "docx")])),
        storage,
        tasks,
        clock,
        ids,
    )

    with pytest.raises(OSError):
        use_case.execute([source("a.txt"), source("b.txt"), source("c.txt")], FileFormat("docx"))

    assert tasks.list_all() == []
    assert storage.blobs == {}
    assert len(storage.discarded) == 1


def test_batch_continues_after_persistence_failure(clock):
    class FailingRepository(InMemoryTaskRepository):
        def update(self, task: ConversionTask, expected_version=None) -> None:
            if task.status is TaskStatus.COMPLETED:
                raise RuntimeError("模拟写盘失败")
            super().update(task, expected_version=expected_version)

    tasks = FailingRepository()
    for task_id in ("t1", "t2"):
        tasks.add(
            ConversionTask.create(
                task_id,
                Document("src", "a.txt", FileFormat("txt"), 1),
                FileFormat("docx"),
                clock(),
            )
        )
    runner = FakeRunner()
    batch = ExecuteConversionUseCase(tasks, runner, clock)

    batch.execute_batch(["t1", "t2"])

    assert runner.calls == ["t1", "t2"]
    assert tasks.get("t1").status is TaskStatus.FAILED
    assert tasks.get("t2").status is TaskStatus.FAILED


def test_stream_size_leaves_cursor_at_start():
    from convert_tool.interfaces.http.routers import _stream_size

    stream = io.BytesIO(b"abcdef")
    stream.seek(2)
    assert _stream_size(stream) == 6
    assert stream.tell() == 0
