from __future__ import annotations

import io
import subprocess
from pathlib import Path

from convert_tool.application.dto import SourceContent
from convert_tool.application.use_cases.ocr import RunOcrUseCase
from convert_tool.application.use_cases.ocr_kernel import OcrRecognitionKernel
from convert_tool.domain.value_objects import (
    CoordinateSpace,
    Document,
    FileFormat,
)
from convert_tool.infrastructure.analysis.pdf_analysis import PyMuPdfDocumentAnalyzer
from convert_tool.infrastructure.ocr import engines
from convert_tool.infrastructure.ocr.engines import (
    TesseractOcrEngine,
    parse_tesseract_output,
)
from convert_tool.infrastructure.ocr.writer import PyMuPdfSearchableWriter
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage

ROOT = Path(__file__).resolve().parent
TSV = (ROOT / "fixtures" / "tesseract_sample.tsv").read_text(encoding="utf-8")


def pymupdf():
    try:
        import pymupdf
        return pymupdf
    except ImportError:
        import fitz
        return fitz


def make_pdf(path: Path) -> bytes:
    document = pymupdf().open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 100), "scanned placeholder")
    document.save(path)
    document.close()
    return path.read_bytes()


def stub_tesseract(monkeypatch, stdout: str = TSV, returncode: int = 0):
    calls: list[list[str]] = []

    def fake_run(command, **kwargs):
        calls.append(list(command))
        return subprocess.CompletedProcess(
            command, returncode, stdout=stdout, stderr=""
        )

    monkeypatch.setattr(engines.subprocess, "run", fake_run)
    return calls


def test_tsv_sample_parses_into_positioned_lines():
    lines = parse_tesseract_output(TSV)

    assert len(lines) == 2
    assert lines[0].text == "Hello World"
    assert lines[0].bbox == (100.0, 200.0, 250.0, 240.0)
    assert abs(lines[0].confidence - 0.9) < 1e-6
    assert lines[1].text == "中文识别"
    assert lines[1].bbox == (100.0, 300.0, 185.0, 338.0)
    assert lines[1].confidence < 0.6


def test_tesseract_engine_maps_tsv_to_page_geometry(tmp_path, monkeypatch):
    source = tmp_path / "scan.pdf"
    make_pdf(source)
    calls = stub_tesseract(monkeypatch)
    engine = TesseractOcrEngine(
        "tesseract", ("chi_sim", "eng"), render_zoom=2.0
    )

    pages = engine.recognize(source)

    assert len(pages) == 1
    page = pages[0]
    assert page.geometry.space is CoordinateSpace.IMAGE_PIXEL
    assert page.geometry.render_zoom == 2.0
    assert page.lines == ("Hello World", "中文识别")
    assert len(page.boxes) == 2
    assert calls[0][0] == "tesseract"
    assert calls[0][1].endswith(".png")
    assert calls[0][2:] == ["stdout", "tsv", "-l", "chi_sim+eng"]


def test_kernel_counts_low_confidence_and_writes_searchable_pdf(
    tmp_path, monkeypatch
):
    source = tmp_path / "scan.pdf"
    target = tmp_path / "searchable.pdf"
    make_pdf(source)
    stub_tesseract(monkeypatch)
    kernel = OcrRecognitionKernel(
        PyMuPdfDocumentAnalyzer(),
        TesseractOcrEngine("tesseract", ("eng",), render_zoom=2.0),
        PyMuPdfSearchableWriter(),
        min_confidence=0.6,
    )

    outcome = kernel.run(source, target, FileFormat("pdf"))

    assert outcome.low_confidence == 1
    assert "1 行低于置信度阈值" in outcome.review_note
    assert len(outcome.pages) == 1
    opened = pymupdf().open(target)
    try:
        text = opened[0].get_text()
    finally:
        opened.close()
    assert "Hello" in text
    assert "中文" in text


def test_sync_ocr_use_case_end_to_end_with_real_storage(tmp_path, monkeypatch):
    storage = LocalFileStorage(tmp_path)
    source_pdf = tmp_path / "input.pdf"
    payload = make_pdf(source_pdf)
    stub_tesseract(monkeypatch)

    engine = TesseractOcrEngine(
        "tesseract", ("eng",), storage, render_zoom=2.0
    )
    use_case = RunOcrUseCase(
        storage,
        engine,
        PyMuPdfSearchableWriter(storage),
        PyMuPdfDocumentAnalyzer(storage),
        min_confidence=0.6,
    )

    ref, filename = use_case.execute(
        [SourceContent("scan.pdf", io.BytesIO(payload), len(payload))],
        FileFormat("pdf"),
    )

    assert filename == "ocr_result.pdf"
    result_path = storage.path_of_ref(ref)
    assert result_path.is_file()
    opened = pymupdf().open(result_path)
    try:
        text = opened[0].get_text()
    finally:
        opened.close()
    assert "Hello" in text
    assert "中文" in text
    assert not storage.exists(
        Document("missing", "input.pdf", FileFormat("pdf"), len(payload))
    )
