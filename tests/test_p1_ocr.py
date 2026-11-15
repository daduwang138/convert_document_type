from __future__ import annotations

import importlib
import io
import shutil
from pathlib import Path

import pytest
from fastapi import UploadFile

from convert_tool.application.dto import SourceContent
from convert_tool.application.use_cases.ocr import (
    AnalyzeDocumentUseCase,
    ListOcrStatusUseCase,
    RunOcrUseCase,
)
from convert_tool.config.settings import Settings
from convert_tool.domain.exceptions import (
    InvalidOperationInputError,
    OcrUnavailableError,
)
from convert_tool.domain.value_objects import (
    FileFormat,
    OcrPage,
    OcrStatus,
)
from convert_tool.infrastructure.analysis.pdf_analysis import PyMuPdfDocumentAnalyzer
from convert_tool.infrastructure.ocr.engines import (
    UnavailableOcrEngine,
    _pymupdf,
)
from convert_tool.infrastructure.ocr.factory import build_ocr_engine
from convert_tool.infrastructure.ocr.writer import PyMuPdfSearchableWriter
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from convert_tool.interfaces.http.container import Container
from convert_tool.interfaces.http.routers import analyze_document, ocr_status
from tests.fixtures.ocr_stub import disable_windows_ocr


def settings_for(tmp_path: Path) -> Settings:
    return Settings(
        storage_dir=tmp_path / "storage",
        web_dir=tmp_path / "web",
        open_browser=False,
    )


def make_pdf(path: Path, pages: int = 1, text: str = "hello document") -> None:
    pymupdf = _pymupdf()
    document = pymupdf.open()
    for _ in range(pages):
        page = document.new_page()
        page.insert_text((72, 72), text)
    document.save(path)
    document.close()


def make_image_pdf(path: Path, tmp_path: Path) -> None:
    pytest.importorskip("PIL")
    from PIL import Image

    image_path = tmp_path / "scan.png"
    Image.new("RGB", (40, 40), "white").save(image_path)
    pymupdf = _pymupdf()
    document = pymupdf.open()
    page = document.new_page()
    page.insert_image(page.rect, filename=str(image_path))
    document.save(path)
    document.close()


def source(path: Path) -> SourceContent:
    return SourceContent(
        name=path.name,
        stream=io.BytesIO(path.read_bytes()),
        size=path.stat().st_size,
    )


class FakeOcrEngine:
    def __init__(self, pages: tuple[OcrPage, ...]) -> None:
        self._pages = pages
        self._status = OcrStatus(engine="fake", available=True)

    @property
    def status(self) -> OcrStatus:
        return self._status

    def recognize(self, source_path: Path) -> tuple[OcrPage, ...]:
        return self._pages


def test_analyzer_detects_text_pdf(tmp_path):
    pdf = tmp_path / "text.pdf"
    make_pdf(pdf, pages=2)

    analysis = PyMuPdfDocumentAnalyzer().analyze(pdf)

    assert analysis.page_count == 2
    assert analysis.text_pages == 2
    assert analysis.scanned_pages == 0
    assert analysis.needs_ocr is False
    assert analysis.blocks
    assert any("hello document" in block.text for block in analysis.blocks)


def test_analyzer_detects_scanned_pdf(tmp_path):
    pdf = tmp_path / "scanned.pdf"
    make_image_pdf(pdf, tmp_path)

    analysis = PyMuPdfDocumentAnalyzer().analyze(pdf)

    assert analysis.page_count == 1
    assert analysis.text_pages == 0
    assert analysis.scanned_pages == 1
    assert analysis.needs_ocr is True


def test_analyze_document_use_case_returns_snapshot(tmp_path):
    pdf = tmp_path / "text.pdf"
    make_pdf(pdf)
    storage = LocalFileStorage(tmp_path / "blobs")
    use_case = AnalyzeDocumentUseCase(storage, PyMuPdfDocumentAnalyzer(storage))

    snapshot = use_case.execute([source(pdf)])

    assert snapshot.page_count == 1
    assert snapshot.needs_ocr is False
    assert snapshot.block_count > 0
    assert snapshot.preview
    assert not list((tmp_path / "blobs" / "blobs").glob("*.pdf"))


def test_ocr_factory_returns_usable_status():
    status = build_ocr_engine().status
    assert isinstance(status, OcrStatus)
    if not status.available:
        assert "onnxruntime" in status.reason or "Tesseract" in status.reason


def test_factory_reports_unavailable_when_all_runtimes_are_absent(monkeypatch):
    import convert_tool.infrastructure.ocr.factory as factory_module

    def failing_import(name):
        raise ImportError(name)

    monkeypatch.setattr(factory_module.importlib, "import_module", failing_import)
    monkeypatch.setattr(factory_module.shutil, "which", lambda name: None)
    disable_windows_ocr(monkeypatch, factory_module)

    engine = build_ocr_engine()

    assert engine.status.available is False
    assert ListOcrStatusUseCase(engine).execute().engine == "none"


def test_run_ocr_rejects_when_engine_unavailable(tmp_path):
    storage = LocalFileStorage(tmp_path / "blobs")
    use_case = RunOcrUseCase(
        storage,
        UnavailableOcrEngine("缺少运行时"),
        PyMuPdfSearchableWriter(storage),
        PyMuPdfDocumentAnalyzer(storage),
    )
    with pytest.raises(OcrUnavailableError, match="缺少运行时"):
        use_case.execute([], FileFormat("pdf"))


def test_run_ocr_rejects_non_pdf_input(tmp_path):
    storage = LocalFileStorage(tmp_path / "blobs")
    use_case = RunOcrUseCase(
        storage,
        FakeOcrEngine((OcrPage(0, ("text",)),)),
        PyMuPdfSearchableWriter(storage),
        PyMuPdfDocumentAnalyzer(storage),
    )
    wrong = SourceContent(name="a.txt", stream=io.BytesIO(b"x"), size=1)
    with pytest.raises(InvalidOperationInputError, match="只接受 PDF"):
        use_case.execute([wrong], FileFormat("pdf"))


def test_run_ocr_produces_searchable_pdf_with_injected_engine(tmp_path):
    pdf = tmp_path / "scan.pdf"
    make_image_pdf(pdf, tmp_path)
    storage = LocalFileStorage(tmp_path / "blobs")
    use_case = RunOcrUseCase(
        storage,
        FakeOcrEngine((OcrPage(0, ("hello ocr", "识别结果")),)),
        PyMuPdfSearchableWriter(storage),
        PyMuPdfDocumentAnalyzer(storage),
    )

    ref, filename = use_case.execute([source(pdf)], FileFormat("pdf"))
    path = storage.path_of_ref(ref)

    assert filename == "ocr_result.pdf"
    document = _pymupdf().open(path)
    try:
        text = document[0].get_text("text")
        assert "hello ocr" in text
        assert "识别结果" in text
    finally:
        document.close()


def test_run_ocr_produces_plain_text(tmp_path):
    pdf = tmp_path / "scan.pdf"
    make_image_pdf(pdf, tmp_path)
    storage = LocalFileStorage(tmp_path / "blobs")
    use_case = RunOcrUseCase(
        storage,
        FakeOcrEngine((OcrPage(0, ("第一行", "第二行")),)),
        PyMuPdfSearchableWriter(storage),
        PyMuPdfDocumentAnalyzer(storage),
    )

    ref, filename = use_case.execute([source(pdf)], FileFormat("txt"))
    path = storage.path_of_ref(ref)

    assert filename == "ocr_result.txt"
    assert "第一行" in path.read_text(encoding="utf-8")


def test_ocr_status_and_analysis_endpoints(tmp_path):
    pdf = tmp_path / "text.pdf"
    make_pdf(pdf)
    container = Container(settings_for(tmp_path))
    try:
        status = ocr_status(container)
        assert isinstance(status.available, bool)

        upload = UploadFile(
            file=io.BytesIO(pdf.read_bytes()),
            filename="text.pdf",
            size=pdf.stat().st_size,
        )
        result = analyze_document(container, [upload])
        assert result.page_count == 1
        assert result.needs_ocr is False
        assert result.preview
    finally:
        container.close()
