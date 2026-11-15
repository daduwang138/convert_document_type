from __future__ import annotations

import io
from pathlib import Path

import pytest

from convert_tool.application.dto import SourceContent
from convert_tool.application.use_cases.ocr import RunOcrUseCase
from convert_tool.domain.value_objects import CoordinateSpace, FileFormat
from convert_tool.infrastructure.analysis.pdf_analysis import PyMuPdfDocumentAnalyzer
from convert_tool.infrastructure.ocr import factory as ocr_factory
from convert_tool.infrastructure.ocr.windows_engine import (
    WindowsMediaOcrEngine,
    windows_ocr_runtime,
)
from convert_tool.infrastructure.ocr.writer import PyMuPdfSearchableWriter
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage

RUNTIME_AVAILABLE, LANGUAGE = windows_ocr_runtime()

pytestmark = pytest.mark.skipif(
    not RUNTIME_AVAILABLE, reason="本机无 Windows.Media.Ocr 运行时"
)


def make_pdf(path: Path, text: str = "OCR SMOKE 123") -> bytes:
    import pymupdf

    document = pymupdf.open()
    page = document.new_page(width=800, height=300)
    page.insert_text((72, 150), text, fontsize=36)
    document.save(path)
    document.close()
    return path.read_bytes()


def test_windows_engine_reports_available_status():
    engine = WindowsMediaOcrEngine()

    assert engine.status.available is True
    assert engine.status.engine == "windows-media-ocr"
    assert LANGUAGE in engine.status.reason


def test_factory_uses_windows_ocr_when_other_engines_absent(monkeypatch):
    def failing_import(name):
        raise ImportError(name)

    monkeypatch.setattr(ocr_factory.importlib, "import_module", failing_import)
    monkeypatch.setattr(ocr_factory.shutil, "which", lambda name: None)

    engine = ocr_factory.build_ocr_engine()

    assert isinstance(engine, WindowsMediaOcrEngine)
    assert engine.status.available is True


def test_real_recognition_returns_positioned_lines(tmp_path):
    source = tmp_path / "smoke.pdf"
    make_pdf(source)

    pages = WindowsMediaOcrEngine(render_zoom=2.0).recognize(source)

    assert len(pages) == 1
    text = " ".join(pages[0].lines)
    assert "123" in text or "OCR" in text
    assert pages[0].boxes
    assert all(box.bbox is not None for box in pages[0].boxes)
    assert pages[0].geometry.space is CoordinateSpace.IMAGE_PIXEL
    assert pages[0].geometry.render_zoom == 2.0


def test_sync_ocr_endpoint_produces_searchable_pdf(tmp_path):
    storage = LocalFileStorage(tmp_path)
    payload = make_pdf(tmp_path / "input.pdf")
    use_case = RunOcrUseCase(
        storage,
        WindowsMediaOcrEngine(storage, 2.0),
        PyMuPdfSearchableWriter(storage),
        PyMuPdfDocumentAnalyzer(storage),
        min_confidence=0.6,
    )

    ref, filename = use_case.execute(
        [SourceContent("smoke.pdf", io.BytesIO(payload), len(payload))],
        FileFormat("pdf"),
    )

    assert filename == "ocr_result.pdf"
    result_path = storage.path_of_ref(ref)
    assert result_path.is_file()
    import pymupdf

    opened = pymupdf.open(result_path)
    try:
        text = opened[0].get_text()
    finally:
        opened.close()
    assert "123" in text or "OCR" in text
