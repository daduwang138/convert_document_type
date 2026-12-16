from __future__ import annotations

import io
from pathlib import Path

import pytest

from convert_tool.application.dto import SourceContent
from convert_tool.application.use_cases.conversion import (
    ExecuteConversionUseCase,
)
from convert_tool.application.use_cases.operations import RunDocumentOperationUseCase
from convert_tool.config.settings import Settings
from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import (
    ConversionError,
    InvalidOperationInputError,
    UnsupportedFormatError,
)
from convert_tool.domain.value_objects import (
    ConversionKey,
    Document,
    FileFormat,
    OperationType,
)
from convert_tool.infrastructure.concurrency import SemaphoreGate
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.pdf import PdfToImageConverter, _pymupdf
from convert_tool.infrastructure.execution.gated_executor import GatedTaskExecutor
from convert_tool.infrastructure.operations.factory import build_operation_registry
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from tests.fixtures.in_memory_task_repository import (
    InMemoryTaskRepository,
)

from .conftest import FakeRunner


def context(
    source: Path,
    source_format: str,
    target: Path,
    target_format: str,
    report_progress=None,
):
    return ConversionContext(
        key=ConversionKey(FileFormat(source_format), FileFormat(target_format)),
        source_path=source,
        target_path=target,
        report_progress=report_progress,
    )


def make_pdf(path: Path, pages: int = 1) -> None:
    pymupdf = _pymupdf()
    document = pymupdf.open()
    for _ in range(pages):
        document.new_page()
    document.save(path)
    document.close()


class RecordingGate:
    def __init__(self) -> None:
        self.events: list[str] = []

    def acquire(self) -> None:
        self.events.append("acquire")

    def release(self) -> None:
        self.events.append("release")


def test_magic_number_rejects_mismatched_pdf(tmp_path):
    storage = LocalFileStorage(tmp_path / "storage")
    with pytest.raises(UnsupportedFormatError, match="不符"):
        storage.store_upload("fake.pdf", io.BytesIO(b"this is not a pdf"))


def test_magic_number_rejects_mismatched_docx(tmp_path):
    storage = LocalFileStorage(tmp_path / "storage")
    with pytest.raises(UnsupportedFormatError, match="不符"):
        storage.store_upload("fake.docx", io.BytesIO(b"not a zip container"))


def test_magic_number_accepts_real_pdf(tmp_path):
    pdf = tmp_path / "real.pdf"
    make_pdf(pdf)
    storage = LocalFileStorage(tmp_path / "storage")
    document = storage.store_upload("real.pdf", io.BytesIO(pdf.read_bytes()))
    assert document.size > 0
    assert storage.read_bytes(document).startswith(b"%PDF")


def test_plain_text_is_not_checked(tmp_path):
    storage = LocalFileStorage(tmp_path / "storage")
    document = storage.store_upload("note.txt", io.BytesIO(b"\x00\x01 arbitrary"))
    assert storage.read_bytes(document) == b"\x00\x01 arbitrary"


def test_webp_header_is_validated(tmp_path):
    storage = LocalFileStorage(tmp_path / "storage")
    valid = b"RIFF" + b"\x00" * 4 + b"WEBP" + b"\x00" * 4
    document = storage.store_upload("a.webp", io.BytesIO(valid))
    assert document.size == len(valid)

    with pytest.raises(UnsupportedFormatError):
        storage.store_upload("b.webp", io.BytesIO(b"RIFF" + b"\x00" * 12))


def test_heic_header_is_validated(tmp_path):
    storage = LocalFileStorage(tmp_path / "storage")
    valid = b"\x00\x00\x00\x1cftypheic" + b"\x00" * 4
    document = storage.store_upload("a.heic", io.BytesIO(valid))
    assert document.size == len(valid)

    with pytest.raises(UnsupportedFormatError):
        storage.store_upload("b.heic", io.BytesIO(b"RIFF" + b"\x00" * 12))


def test_avif_and_psd_headers_are_validated(tmp_path):
    storage = LocalFileStorage(tmp_path / "storage")
    avif = b"\x00\x00\x00\x1cftypavif" + b"\x00" * 4
    document = storage.store_upload("a.avif", io.BytesIO(avif))
    assert document.size == len(avif)
    with pytest.raises(UnsupportedFormatError):
        storage.store_upload("b.avif", io.BytesIO(b"RIFF" + b"\x00" * 12))

    psd = b"8BPS" + b"\x00" * 12
    document = storage.store_upload("a.psd", io.BytesIO(psd))
    assert document.size == len(psd)
    with pytest.raises(UnsupportedFormatError):
        storage.store_upload("b.psd", io.BytesIO(b"\x89PNG\r\n\x1a\n" + b"\x00" * 4))


def test_pdf_page_limit(tmp_path):
    pdf = tmp_path / "multi.pdf"
    make_pdf(pdf, pages=2)
    with pytest.raises(ConversionError, match="超过单任务上限"):
        PdfToImageConverter(max_pages=1).convert(context(pdf, "pdf", tmp_path / "out.tiff", "tiff"))


def test_image_page_limit_hint_points_to_image_env(tmp_path):
    """导图超限时要提示 CONVERT_MAX_IMAGE_PAGES，而不是转 Word 的开关。"""
    pdf = tmp_path / "multi.pdf"
    make_pdf(pdf, pages=2)
    with pytest.raises(ConversionError, match="CONVERT_MAX_IMAGE_PAGES"):
        PdfToImageConverter(max_pages=1).convert(context(pdf, "pdf", tmp_path / "out.zip", "png"))


def test_multi_page_png_reports_progress(tmp_path):
    pdf = tmp_path / "multi.pdf"
    make_pdf(pdf, pages=3)
    seen: list[int] = []
    converter = PdfToImageConverter()
    converter.convert(context(pdf, "pdf", tmp_path / "out.zip", "png", report_progress=seen.append))
    assert seen and seen[-1] == 100
    assert seen == sorted(seen)


def test_settings_image_and_pptx_caps(monkeypatch):
    """导图/导 PPT 的上限独立配置，默认放宽到 2000 页。"""
    monkeypatch.setenv("CONVERT_MAX_IMAGE_PAGES", "3000")
    monkeypatch.setenv("CONVERT_MAX_PPTX_PAGES", "4000")
    settings = Settings.from_env()
    assert settings.max_image_pages == 3000
    assert settings.max_pptx_pages == 4000
    defaults = Settings(storage_dir=Path("."), web_dir=Path("."))
    assert defaults.max_image_pages == 2000


def test_render_zoom_affects_output_size(tmp_path):
    pytest.importorskip("PIL")
    from PIL import Image

    pdf = tmp_path / "one.pdf"
    make_pdf(pdf)
    small = tmp_path / "small.png"
    large = tmp_path / "large.png"
    PdfToImageConverter(zoom=0.5).convert(context(pdf, "pdf", small, "png"))
    PdfToImageConverter(zoom=2.0).convert(context(pdf, "pdf", large, "png"))

    assert Image.open(small).size[0] < Image.open(large).size[0]


def test_operation_rejects_wrong_input_format(tmp_path):
    storage = LocalFileStorage(tmp_path / "blobs")
    registry = build_operation_registry()
    use_case = RunDocumentOperationUseCase(registry, registry, storage)
    sources = [
        SourceContent(name=f"a{index}.txt", stream=io.BytesIO(b"x"), size=1) for index in range(2)
    ]

    with pytest.raises(InvalidOperationInputError, match="只接受"):
        use_case.execute(OperationType.MANAGE_PAGES, sources)


def test_executor_gate_acquires_and_releases(clock):
    tasks = InMemoryTaskRepository()
    tasks.add(
        ConversionTask.create(
            "t1",
            Document("src", "a.txt", FileFormat("txt"), 1),
            FileFormat("docx"),
            clock(),
        )
    )
    gate = RecordingGate()
    executor = GatedTaskExecutor(gate)
    batch = ExecuteConversionUseCase(tasks, FakeRunner(), clock)

    executor.run(lambda: batch.execute_batch(["t1"]))

    assert gate.events == ["acquire", "release"]


def test_executor_releases_gate_when_work_fails():
    gate = RecordingGate()
    executor = GatedTaskExecutor(gate)

    def boom():
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        executor.run(boom)

    assert gate.events == ["acquire", "release"]


def test_semaphore_gate_is_bounded():
    gate = SemaphoreGate(1)
    gate.acquire()
    gate.release()
    with pytest.raises(ValueError):
        gate.release()


def test_settings_expose_new_limits():
    settings = Settings(storage_dir=Path("."), web_dir=Path("."))
    assert settings.max_pdf_pages == 200
    assert settings.render_zoom == 1.6
    from convert_tool.config.settings import auto_concurrency

    assert settings.max_concurrent_batches == auto_concurrency()
