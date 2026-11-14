from __future__ import annotations

import io
from datetime import datetime, timezone
from pathlib import Path

import pytest

from convert_tool.application.dto import SourceContent
from convert_tool.application.use_cases.ocr_pipeline import OcrPipelineUseCase
from convert_tool.application.use_cases.queries import QueryTasksUseCase
from convert_tool.config.settings import Settings
from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import (
    ConversionKey,
    FileFormat,
    OcrLine,
    OcrPage,
    OcrStatus,
    StageStatus,
)
from convert_tool.infrastructure.analysis.pdf_analysis import PyMuPdfDocumentAnalyzer
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.factory import build_converter_registry
from convert_tool.infrastructure.converters.pdf import _pymupdf
from convert_tool.infrastructure.converters.table import PdfToXlsxConverter
from convert_tool.infrastructure.ocr import factory as ocr_factory
from convert_tool.infrastructure.ocr.engines import TesseractOcrEngine
from convert_tool.infrastructure.ocr.factory import build_ocr_engine
from convert_tool.infrastructure.ocr.writer import PyMuPdfSearchableWriter
from convert_tool.infrastructure.persistence.json_task_repository import (
    JsonFileTaskRepository,
)
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


def make_table_pdf(path: Path, cells: list[list[str]]) -> None:
    pymupdf = _pymupdf()
    document = pymupdf.open()
    page = document.new_page()
    columns = [50, 150, 250, 350]
    rows = [50, 90, 130, 170]
    for x in columns:
        page.draw_line((x, rows[0]), (x, rows[-1]), width=1)
    for y in rows:
        page.draw_line((columns[0], y), (columns[-1], y), width=1)
    for row_index, row in enumerate(cells):
        for column_index, value in enumerate(row):
            page.insert_text(
                (columns[column_index] + 5, rows[row_index] + 15),
                value,
                fontsize=9,
            )
    document.save(path)
    document.close()


def make_text_pdf(path: Path) -> None:
    pymupdf = _pymupdf()
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 200), "just plain paragraph text")
    document.save(path)
    document.close()


def convert(source: Path, target: Path) -> None:
    PdfToXlsxConverter().convert(
        ConversionContext(
            key=ConversionKey(FileFormat("pdf"), FileFormat("xlsx")),
            source_path=source,
            target_path=target,
        )
    )


def test_pdf_table_to_xlsx_extracts_cells(tmp_path):
    pytest.importorskip("openpyxl")
    from openpyxl import load_workbook

    source = tmp_path / "table.pdf"
    target = tmp_path / "table.xlsx"
    make_table_pdf(source, [["Name", "Qty", "Note"], ["A", "2", "hello"]])

    convert(source, target)

    workbook = load_workbook(target, data_only=True)
    values = [
        str(cell.value)
        for sheet in workbook.worksheets
        for row in sheet.iter_rows()
        for cell in row
        if cell.value is not None
    ]
    assert "Name" in values
    assert "A" in values
    assert "hello" in values
    workbook.close()


def test_pdf_table_converter_guards_formula_injection(tmp_path):
    pytest.importorskip("openpyxl")
    from openpyxl import load_workbook

    source = tmp_path / "formula.pdf"
    target = tmp_path / "formula.xlsx"
    make_table_pdf(source, [["Name", "Value"], ["payload", "=1+1"]])

    convert(source, target)

    workbook = load_workbook(target)
    types = [
        cell.data_type
        for sheet in workbook.worksheets
        for row in sheet.iter_rows()
        for cell in row
        if cell.value is not None
    ]
    assert "f" not in types
    workbook.close()


def test_pdf_without_tables_raises_clear_error(tmp_path):
    source = tmp_path / "plain.pdf"
    make_text_pdf(source)

    with pytest.raises(ConversionError, match="线框表格"):
        convert(source, tmp_path / "out.xlsx")


def test_registry_exposes_pdf_to_xlsx():
    registry = build_converter_registry()
    capability = registry.find(
        ConversionKey(FileFormat("pdf"), FileFormat("xlsx"))
    )
    assert capability is not None
    assert capability.available is True
    assert "表格" in capability.label


class BoxedOcrEngine:
    def __init__(self, low: float, high: float) -> None:
        self._scores = (low, high)
        self._status = OcrStatus(engine="fake", available=True)

    @property
    def status(self) -> OcrStatus:
        return self._status

    def recognize(self, source_path: Path) -> tuple[OcrPage, ...]:
        lines = (
            OcrLine("第一行", (10.0, 10.0, 60.0, 20.0), self._scores[0]),
            OcrLine("第二行", (10.0, 30.0, 60.0, 40.0), self._scores[1]),
        )
        return (OcrPage(0, tuple(line.text for line in lines), lines),)


def build_pipeline(tmp_path: Path, engine, min_confidence: float = 0.6):
    storage = LocalFileStorage(tmp_path / "blobs")
    tasks = JsonFileTaskRepository(tmp_path / "tasks.json")
    use_case = OcrPipelineUseCase(
        storage,
        tasks,
        PyMuPdfDocumentAnalyzer(storage),
        engine,
        PyMuPdfSearchableWriter(storage),
        lambda: NOW,
        lambda: "task-1",
        min_confidence,
    )
    return use_case, tasks


def source_of(path: Path) -> SourceContent:
    return SourceContent(
        name=path.name,
        stream=io.BytesIO(path.read_bytes()),
        size=path.stat().st_size,
    )


def test_low_confidence_lines_produce_review_note(tmp_path):
    pdf = tmp_path / "plain.pdf"
    make_text_pdf(pdf)
    use_case, tasks = build_pipeline(tmp_path, BoxedOcrEngine(0.3, 0.95))

    task_id = use_case.create([source_of(pdf)], FileFormat("pdf"))
    use_case.execute(task_id)
    task = tasks.get(task_id)

    recognize = next(stage for stage in task.stages if stage.name == "recognize")
    assert recognize.status is StageStatus.COMPLETED
    assert "1 行低于置信度阈值 0.60" in recognize.message
    assert "建议人工校对" in recognize.message

    snapshot = QueryTasksUseCase(tasks).execute([task_id])[0]
    assert any("建议人工校对" in stage.message for stage in snapshot.stages)


def test_high_confidence_lines_produce_no_review_note(tmp_path):
    pdf = tmp_path / "plain.pdf"
    make_text_pdf(pdf)
    use_case, tasks = build_pipeline(tmp_path, BoxedOcrEngine(0.92, 0.98))

    task_id = use_case.create([source_of(pdf)], FileFormat("pdf"))
    use_case.execute(task_id)

    recognize = next(
        stage for stage in tasks.get(task_id).stages if stage.name == "recognize"
    )
    assert recognize.message == ""


def test_custom_confidence_threshold_is_applied(tmp_path):
    pdf = tmp_path / "plain.pdf"
    make_text_pdf(pdf)
    use_case, tasks = build_pipeline(
        tmp_path, BoxedOcrEngine(0.7, 0.9), min_confidence=0.8
    )

    task_id = use_case.create([source_of(pdf)], FileFormat("pdf"))
    use_case.execute(task_id)

    recognize = next(
        stage for stage in tasks.get(task_id).stages if stage.name == "recognize"
    )
    assert "0.80" in recognize.message


def test_settings_parse_ocr_languages():
    settings = Settings(
        storage_dir=Path("."),
        web_dir=Path("."),
        ocr_languages="chi_sim, eng,,",
    )
    assert settings.ocr_language_list == ("chi_sim", "eng")
    assert settings.ocr_min_confidence == 0.6


def test_configured_languages_bypass_auto_detection(monkeypatch):
    original_import = ocr_factory.importlib.import_module

    def failing_import(name):
        if name == "rapidocr_onnxruntime":
            raise ImportError("mocked")
        return original_import(name)

    def should_not_run(executable):
        raise AssertionError("配置语言后不应再自动探测")

    monkeypatch.setattr(ocr_factory.importlib, "import_module", failing_import)
    monkeypatch.setattr(
        ocr_factory.shutil, "which", lambda name: "tesseract" if name == "tesseract" else None
    )
    monkeypatch.setattr(ocr_factory, "_tesseract_languages", should_not_run)

    engine = build_ocr_engine(("chi_sim", "eng"))

    assert isinstance(engine, TesseractOcrEngine)
    assert "chi_sim+eng" in engine.status.reason
