from __future__ import annotations

import subprocess
import sys
import types
from pathlib import Path

from convert_tool.application.use_cases.ocr import OcrStatusSnapshot
from convert_tool.application.use_cases.transformation_sources import (
    StaticTransformationDescriptor,
    compose_transformations,
)
from convert_tool.domain.value_objects import (
    CoordinateSpace,
    FileFormat,
    OcrGeometry,
    OcrLine,
    OcrPage,
)
from convert_tool.infrastructure.converters.pdf import _pymupdf
from convert_tool.infrastructure.ocr import engines as engines_module
from convert_tool.infrastructure.ocr.engines import (
    RapidOcrEngine,
    parse_tesseract_output,
)
from convert_tool.infrastructure.ocr.factory import build_ocr_engine
from convert_tool.infrastructure.ocr.writer import PyMuPdfSearchableWriter

TSV_HEADER = (
    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"
)


def make_pdf(path: Path) -> None:
    pymupdf = _pymupdf()
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 200), "content")
    document.save(path)
    document.close()


def test_pdf_point_geometry_is_identity():
    geometry = OcrGeometry(2.0, CoordinateSpace.PDF_POINT)
    assert geometry.to_pdf_point((100.0, 200.0, 180.0, 240.0)) == (
        100.0,
        200.0,
        180.0,
        240.0,
    )


def test_image_pixel_geometry_scales_by_zoom():
    geometry = OcrGeometry(2.0, CoordinateSpace.IMAGE_PIXEL)
    assert geometry.to_pdf_point((100.0, 200.0, 270.0, 240.0)) == (
        50.0,
        100.0,
        135.0,
        120.0,
    )


def test_default_page_geometry_is_pdf_point():
    page = OcrPage(0, ("text",))
    assert page.geometry.space is CoordinateSpace.PDF_POINT


def test_tesseract_engine_declares_image_pixel_geometry(tmp_path, monkeypatch):
    stdout = "\n".join(
        (
            TSV_HEADER,
            "5\t1\t1\t1\t1\t1\t100\t200\t80\t40\t90.0\thello",
        )
    )
    monkeypatch.setattr(
        engines_module,
        "iter_render_pages",
        lambda document, storage=None, zoom=2.0: iter([b"fake-png"]),
    )
    monkeypatch.setattr(engines_module, "page_count", lambda document, storage=None: 1)
    monkeypatch.setattr(
        engines_module.subprocess,
        "run",
        lambda command, **kwargs: subprocess.CompletedProcess(command, 0, stdout=stdout, stderr=""),
    )
    engine = engines_module.TesseractOcrEngine("tesseract", ("eng",), render_zoom=1.5)

    pages = engine.recognize(tmp_path / "a.pdf")

    assert pages[0].geometry.space is CoordinateSpace.IMAGE_PIXEL
    assert pages[0].geometry.render_zoom == 1.5
    assert pages[0].boxes[0].bbox == (100.0, 200.0, 180.0, 240.0)


def test_factory_injects_render_zoom(monkeypatch):
    monkeypatch.setitem(
        sys.modules, "rapidocr_onnxruntime", types.ModuleType("rapidocr_onnxruntime")
    )

    engine = build_ocr_engine((), None, 3.0)

    assert isinstance(engine, RapidOcrEngine)
    assert engine._zoom == 3.0


def test_writer_scales_image_pixel_bbox(tmp_path):
    source = tmp_path / "source.pdf"
    target = tmp_path / "searchable.pdf"
    make_pdf(source)
    line = OcrLine("positioned", (200.0, 200.0, 280.0, 240.0), 0.9)
    page = OcrPage(
        0,
        ("positioned",),
        (line,),
        OcrGeometry(2.0, CoordinateSpace.IMAGE_PIXEL),
    )

    PyMuPdfSearchableWriter().write(source, [page], target, FileFormat("pdf"))

    document = _pymupdf().open(target)
    try:
        words = [word for word in document[0].get_text("words") if word[4] == "positioned"]
        assert words
        assert abs(words[0][0] - 100.0) < 30
    finally:
        document.close()


def test_writer_does_not_scale_pdf_point_bbox(tmp_path):
    source = tmp_path / "source.pdf"
    target = tmp_path / "searchable.pdf"
    make_pdf(source)
    line = OcrLine("positioned", (200.0, 200.0, 280.0, 240.0), 0.9)
    page = OcrPage(0, ("positioned",), (line,))

    PyMuPdfSearchableWriter().write(source, [page], target, FileFormat("pdf"))

    document = _pymupdf().open(target)
    try:
        words = [word for word in document[0].get_text("words") if word[4] == "positioned"]
        assert words
        assert abs(words[0][0] - 200.0) < 30
    finally:
        document.close()


def test_parser_keeps_raw_pixel_coordinates():
    stdout = "\n".join((TSV_HEADER, "5\t1\t1\t1\t1\t1\t100\t200\t80\t40\t90.0\thello"))
    lines = parse_tesseract_output(stdout)
    assert lines[0].bbox == (100.0, 200.0, 180.0, 240.0)


def test_compose_transformations_without_capabilities():
    items = compose_transformations((), (), OcrStatusSnapshot("none", False, ""))

    assert [item.kind for item in items] == ["ocr"]


def test_ocr_transformation_reflects_runtime_status():
    descriptor = StaticTransformationDescriptor(
        kind="ocr",
        source="pdf",
        target="pdf",
        identifier="ocr",
        label="OCR",
        quality="best_effort",
        min_files=1,
        max_files=1,
    )

    items = compose_transformations(
        (), (), OcrStatusSnapshot("none", False, "缺少运行时"), descriptor
    )
    ocr_item = next(item for item in items if item.kind == "ocr")

    assert ocr_item.available is False
    assert ocr_item.reason == "缺少运行时"
    assert ocr_item.quality == "best_effort"


def test_aggregate_case_has_no_hardcoded_metadata():
    from convert_tool.application.use_cases import transformations as module

    source = Path(module.__file__).read_text(encoding="utf-8")
    assert "merge_pdf" not in source
    assert "pdf->" not in source
    assert "扫描件" not in source


def test_container_aggregates_three_capability_kinds(tmp_path):
    from convert_tool.config.settings import Settings
    from convert_tool.interfaces.http.container import Container

    container = Container(
        Settings(
            storage_dir=tmp_path / "storage",
            web_dir=tmp_path / "web",
            open_browser=False,
        )
    )
    try:
        kinds = {item.kind for item in container.list_transformations.execute()}
        assert kinds == {"conversion", "operation", "ocr"}
    finally:
        container.close()
