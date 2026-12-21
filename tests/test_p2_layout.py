from __future__ import annotations

import io
from pathlib import Path

import pytest
from fastapi import UploadFile

from convert_tool.application.use_cases.ocr import AnalyzeDocumentUseCase
from convert_tool.domain.value_objects import (
    CoordinateSpace,
    FileFormat,
    OcrGeometry,
    OcrLine,
    OcrPage,
    RegionKind,
)
from convert_tool.infrastructure.analysis.formula import looks_like_formula
from convert_tool.infrastructure.analysis.pdf_analysis import (
    PyMuPdfDocumentAnalyzer,
    _detect_regions,
)
from convert_tool.infrastructure.ocr.engines import (
    DEFAULT_RENDER_ZOOM,
    _pymupdf,
    parse_tesseract_output,
)
from convert_tool.infrastructure.ocr.writer import PyMuPdfSearchableWriter
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from convert_tool.interfaces.http.container import Container
from convert_tool.interfaces.http.routers import analyze_uploads
from tests.conftest import settings_for

TSV_HEADER = (
    "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext"
)


def make_pdf(path: Path, text: str = "ordinary paragraph") -> None:
    pymupdf = _pymupdf()
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 200), text)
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


class _Rect:
    width = 595.0
    height = 842.0


class _FakeTables:
    def __init__(self, tables) -> None:
        self.tables = tables


class _FakeTable:
    bbox = (10.0, 10.0, 200.0, 100.0)


class _FakePage:
    def __init__(self, blocks=(), tables=None) -> None:
        self.rect = _Rect()
        self._blocks = blocks
        self._tables = tables

    def get_text(self, mode, sort=False):
        return "content" if mode == "text" else self._blocks

    def find_tables(self):
        if self._tables is None:
            raise AttributeError("find_tables unavailable")
        return _FakeTables(self._tables)


def test_parse_tsv_scales_bbox_and_aggregates_confidence():
    stdout = "\n".join(
        (
            TSV_HEADER,
            "5\t1\t1\t1\t1\t1\t100\t200\t80\t40\t90.0\thello",
            "5\t1\t1\t1\t1\t2\t190\t200\t80\t40\t80.0\tworld",
        )
    )

    lines = parse_tesseract_output(stdout)

    assert len(lines) == 1
    assert lines[0].text == "hello world"
    assert lines[0].bbox == (100.0, 200.0, 270.0, 240.0)
    assert abs(lines[0].confidence - 0.85) < 1e-6
    geometry = OcrGeometry(DEFAULT_RENDER_ZOOM, CoordinateSpace.IMAGE_PIXEL)
    assert geometry.to_pdf_point(lines[0].bbox) == (50.0, 100.0, 135.0, 120.0)


def test_parse_tsv_joins_cjk_without_extra_spaces():
    stdout = "\n".join(
        (
            TSV_HEADER,
            "5\t1\t1\t1\t1\t1\t10\t20\t20\t20\t95.0\t你",
            "5\t1\t1\t1\t1\t2\t32\t20\t20\t20\t95.0\t好",
        )
    )

    lines = parse_tesseract_output(stdout)

    assert lines[0].text == "你好"
    assert lines[0].bbox == (10.0, 20.0, 52.0, 40.0)


def test_plain_output_falls_back_without_boxes():
    lines = parse_tesseract_output("你好\nWorld\n")

    assert tuple(line.text for line in lines) == ("你好", "World")
    assert all(line.bbox is None for line in lines)


def test_writer_places_hidden_text_near_bbox(tmp_path):
    source = tmp_path / "scan.pdf"
    make_image_pdf(source, tmp_path)
    target = tmp_path / "searchable.pdf"
    line = OcrLine(text="positioned", bbox=(100.0, 100.0, 190.0, 120.0), confidence=0.9)

    PyMuPdfSearchableWriter().write(
        source,
        [OcrPage(page=0, lines=("positioned",), boxes=(line,))],
        target,
        FileFormat("pdf"),
    )

    document = _pymupdf().open(target)
    try:
        words = document[0].get_text("words")
        matches = [word for word in words if word[4] == "positioned"]
        assert matches
        assert abs(matches[0][0] - 100.0) < 30
    finally:
        document.close()


def test_writer_falls_back_when_no_boxes(tmp_path):
    source = tmp_path / "scan.pdf"
    make_image_pdf(source, tmp_path)
    target = tmp_path / "fallback.pdf"

    PyMuPdfSearchableWriter().write(
        source,
        [OcrPage(page=0, lines=("fallback",), boxes=())],
        target,
        FileFormat("pdf"),
    )

    document = _pymupdf().open(target)
    try:
        assert "fallback" in document[0].get_text("text")
    finally:
        document.close()


def test_formula_heuristic_is_conservative():
    assert looks_like_formula("∑∫ α² + β² = γ²") is True
    assert looks_like_formula("这是一段完全普通的正文内容") is False
    assert looks_like_formula("") is False


def test_detect_regions_marks_formula_and_header_footer():
    formula = (10.0, 100.0, 200.0, 130.0, "∑∫ α² + β² = γ²", 0, 0)
    header = (10.0, 8.0, 200.0, 20.0, "第 1 页", 0, 0)

    regions = _detect_regions(_FakePage(blocks=(formula, header)), 0)
    kinds = {region.kind for region in regions}

    assert RegionKind.FORMULA in kinds
    assert RegionKind.HEADER_FOOTER in kinds
    assert RegionKind.TEXT in kinds
    formula_region = next(r for r in regions if r.kind is RegionKind.FORMULA)
    assert formula_region.confidence < 1.0
    assert "校对" in formula_region.note


def test_detect_regions_marks_tables_and_images():
    image_block = (10.0, 100.0, 200.0, 200.0, b"\x89PNG", 0, 1)

    regions = _detect_regions(_FakePage(blocks=(image_block,), tables=[_FakeTable()]), 0)
    kinds = {region.kind for region in regions}

    assert RegionKind.IMAGE in kinds
    assert RegionKind.TABLE in kinds


def test_detect_regions_survives_missing_table_api():
    regions = _detect_regions(_FakePage(blocks=(), tables=None), 0)
    assert regions == []


def test_analyzer_reports_regions_for_text_pdf(tmp_path):
    pdf = tmp_path / "text.pdf"
    make_pdf(pdf)

    analysis = PyMuPdfDocumentAnalyzer().analyze(pdf)

    assert analysis.regions
    assert any(region.kind is RegionKind.TEXT for region in analysis.regions)


def test_analysis_snapshot_exposes_region_counts(tmp_path):
    pdf = tmp_path / "text.pdf"
    make_pdf(pdf)
    storage = LocalFileStorage(tmp_path / "blobs")
    use_case = AnalyzeDocumentUseCase(storage, PyMuPdfDocumentAnalyzer(storage))
    from convert_tool.application.dto import SourceContent

    snapshot = use_case.execute(
        [
            SourceContent(
                name="text.pdf",
                stream=io.BytesIO(pdf.read_bytes()),
                size=pdf.stat().st_size,
            )
        ]
    )

    assert snapshot.region_counts.get("text", 0) > 0
    assert snapshot.formula_notes == ()


def test_analysis_endpoint_exposes_region_contract(tmp_path):
    pdf = tmp_path / "text.pdf"
    make_pdf(pdf)
    container = Container(settings_for(tmp_path))
    try:
        upload = UploadFile(
            file=io.BytesIO(pdf.read_bytes()),
            filename="text.pdf",
            size=pdf.stat().st_size,
        )
        response = analyze_uploads(container, [upload])
        assert response.region_counts.get("text", 0) > 0
        assert response.formula_notes == ()
    finally:
        container.close()


def test_double_column_pdf_avoids_fake_tables(tmp_path):
    """双栏正文不能被 pdf2docx 误判成表格（排版跑）。"""
    import pymupdf

    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.factory import (
        build_converter_registry,
    )

    source = tmp_path / "double.pdf"
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    for index in range(5):
        page.insert_text((50, 80 + index * 18), f"Left column line {index} words", fontsize=10)
        page.insert_text((310, 80 + index * 18), f"Right column line {index} words", fontsize=10)
    for row in range(6):
        for col in range(4):
            page.insert_text((50 + col * 70, 400 + row * 18), f"v{row}{col}", fontsize=10)
    document.save(str(source))
    document.close()

    target = tmp_path / "out.docx"
    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    build_converter_registry().resolve(key).convert(ConversionContext(key, source, target))

    from docx import Document

    result = Document(str(target))
    assert len(result.tables) == 0
    from docx.oxml.ns import qn

    # 页数守护可能把页数漂移的流式结果回退为定位式固定版式，文字仍在浮动文本框里，
    # 因此按全部 w:t（含文本框）检查，而不是只取 document.paragraphs。
    text = "\n".join(node.text or "" for node in result.element.body.iter(qn("w:t")))
    assert "Left column line 0" in text and "Right column line 0" in text


def test_docx_conversion_guards_huge_documents(tmp_path):
    """超大 PDF 转 Word 必须给出耗时预估与替代路径，而不是无提示地跑几十分钟。"""
    import pymupdf
    import pytest

    from convert_tool.domain.exceptions import ConversionError
    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.factory import (
        ConverterOptions,
        build_converter_registry,
    )

    source = tmp_path / "big.pdf"
    document = pymupdf.open()
    for index in range(3):
        page = document.new_page()
        page.insert_text((72, 72), f"page {index} text")
    document.save(source)
    document.close()

    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    registry = build_converter_registry(options=ConverterOptions(max_docx_pages=2))
    with pytest.raises(ConversionError) as error:
        registry.resolve(key).convert(ConversionContext(key, source, tmp_path / "out.docx"))

    message = str(error.value)
    assert "超出单次转 Word 的上限" in message
    assert "分钟" in message
    assert "Markdown" in message


def test_scanned_docx_guard_uses_ocr_rate(tmp_path):
    """扫描件上限更严，且提示按 OCR 速率估算。"""
    import pymupdf
    import pytest

    from convert_tool.domain.exceptions import ConversionError
    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.factory import (
        ConverterOptions,
        build_converter_registry,
    )

    source = tmp_path / "scan.pdf"
    document = pymupdf.open()
    document.new_page()  # 无文本层 → 扫描件
    document.save(source)
    document.close()

    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    registry = build_converter_registry(options=ConverterOptions(max_scanned_docx_pages=0))
    with pytest.raises(ConversionError) as error:
        registry.resolve(key).convert(ConversionContext(key, source, tmp_path / "out.docx"))

    assert "OCR" in str(error.value)


def test_detect_regions_does_not_reparse_when_page_info_provided():
    from convert_tool.infrastructure.analysis.pdf_analysis import _page_text_info

    class NoReparsePage(_FakePage):
        def get_text(self, mode, sort=False):
            raise AssertionError("已提供 blocks 与 span_sizes，不应再次解析页面文本")

    header = (10.0, 8.0, 200.0, 20.0, "第 1 页", 0, 0)
    regions = _detect_regions(NoReparsePage(tables=None), 0, blocks=[header], span_sizes=[])

    assert regions and regions[0].kind is RegionKind.HEADER_FOOTER

    class DictPage:
        def get_text(self, mode, sort=False):
            assert mode == "dict"
            return {
                "blocks": [
                    {
                        "type": 0,
                        "bbox": (10.0, 20.0, 100.0, 40.0),
                        "lines": [
                            {"spans": [{"text": "标题", "size": 18.0, "bbox": (10, 20, 100, 40)}]}
                        ],
                    }
                ]
            }

    blocks, spans = _page_text_info(DictPage())
    assert blocks[0][4] == "标题"
    assert spans == [((10.0, 20.0, 100.0, 40.0), 18.0)]
