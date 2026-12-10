from __future__ import annotations

import io
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from convert_tool.application.dto import DocumentUnderstandingSnapshot, SourceContent
from convert_tool.application.upload import UploadPolicy
from convert_tool.application.use_cases.ocr import OcrStatusSnapshot
from convert_tool.application.use_cases.transformation_sources import (
    compose_transformations,
)
from convert_tool.application.use_cases.understanding import ParseDocumentUseCase
from convert_tool.config.settings import Settings
from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.domain.value_objects import (
    Document,
    InsightKind,
)
from convert_tool.infrastructure.analysis.pdf_analysis import PyMuPdfDocumentAnalyzer
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from convert_tool.infrastructure.understanding.heuristic import (
    HeuristicUnderstandingProvider,
    _overlaps,
)
from convert_tool.interfaces.http.app import create_app
from convert_tool.interfaces.http.container import Container
from convert_tool.interfaces.http.routers import understand_document
from tests.conftest import ROOT
from tests.fixtures.eval_samples import make_mixed_layout_pdf


def make_pdf(tmp_path: Path, lines: tuple[str, ...]) -> bytes:
    import pymupdf

    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    for index, line in enumerate(lines):
        page.insert_text((72, 100 + index * 80), line, fontsize=12)
    path = tmp_path / "doc.pdf"
    document.save(path)
    document.close()
    return path.read_bytes()


def blank_pdf(tmp_path: Path) -> bytes:
    import pymupdf

    document = pymupdf.open()
    document.new_page(width=595, height=842)
    path = tmp_path / "blank.pdf"
    document.save(path)
    document.close()
    return path.read_bytes()


class ImmediateExecutor:
    def run(self, action):
        return action()


class FakeUpload:
    def __init__(self, data: bytes, name: str = "doc.pdf") -> None:
        self.file = io.BytesIO(data)
        self.filename = name


class StubProvider:
    def __init__(self, name: str, available: bool) -> None:
        self.name = name
        self.available = available

    def parse(self, document: Document):
        raise AssertionError("not used")


def test_overlaps_detects_intersection():
    assert _overlaps((0, 0, 10, 10), (5, 5, 15, 15)) is True
    assert _overlaps((0, 0, 10, 10), (20, 20, 30, 30)) is False


def test_heuristic_extracts_structured_text(tmp_path):
    payload = make_pdf(
        tmp_path,
        (
            "Project Report",
            "1. Introduction",
            "Author: Alice",
            "Status: active",
            "This is an ordinary paragraph of text.",
        ),
    )
    source = tmp_path / "structured.pdf"
    source.write_bytes(payload)

    result = HeuristicUnderstandingProvider(PyMuPdfDocumentAnalyzer()).parse(source)

    assert result.provider == "heuristic"
    assert result.page_count == 1
    kinds = {item.kind for item in result.insights}
    assert InsightKind.TITLE in kinds
    assert InsightKind.SECTION in kinds
    assert InsightKind.PARAGRAPH in kinds
    pairs = {
        (item.key, item.value) for item in result.insights if item.kind is InsightKind.KEY_VALUE
    }
    assert ("Author", "Alice") in pairs
    assert ("Status", "active") in pairs
    assert "heuristic" in result.summary


def test_heuristic_maps_layout_regions(tmp_path):
    source = tmp_path / "mixed.pdf"
    make_mixed_layout_pdf(source)

    result = HeuristicUnderstandingProvider(PyMuPdfDocumentAnalyzer()).parse(source)

    kinds = {item.kind for item in result.insights}
    assert InsightKind.TABLE in kinds
    assert InsightKind.FORMULA in kinds
    assert InsightKind.IMAGE in kinds
    assert any(
        item.kind is InsightKind.FORMULA and "LaTeX" in item.note for item in result.insights
    )
    assert not any("Header:" in item.text for item in result.insights)


def test_heuristic_warns_on_scanned_pages(tmp_path):
    source = tmp_path / "blank.pdf"
    source.write_bytes(blank_pdf(tmp_path))

    result = HeuristicUnderstandingProvider(PyMuPdfDocumentAnalyzer()).parse(source)

    assert result.warnings
    assert any("OCR" in item for item in result.warnings)


def test_parse_use_case_rejects_invalid_input(tmp_path):
    storage = LocalFileStorage(tmp_path)
    provider = HeuristicUnderstandingProvider(PyMuPdfDocumentAnalyzer(storage))
    use_case = ParseDocumentUseCase(storage, [provider])
    payload = make_pdf(tmp_path, ("Hello",))

    with pytest.raises(InvalidOperationInputError, match="一次只处理一个"):
        use_case.execute(
            [
                SourceContent("a.pdf", io.BytesIO(payload), len(payload)),
                SourceContent("b.pdf", io.BytesIO(payload), len(payload)),
            ]
        )
    with pytest.raises(InvalidOperationInputError, match="只接受"):
        use_case.execute([SourceContent("a.txt", io.BytesIO(b"plain"), 5)])


def test_parse_use_case_end_to_end_discards_upload(tmp_path):
    storage = LocalFileStorage(tmp_path)
    provider = HeuristicUnderstandingProvider(PyMuPdfDocumentAnalyzer(storage))
    use_case = ParseDocumentUseCase(storage, [provider])
    payload = make_pdf(tmp_path, ("Author: Alice", "1. Introduction"))

    snapshot = use_case.execute([SourceContent("doc.pdf", io.BytesIO(payload), len(payload))])

    assert snapshot.provider == "heuristic"
    assert snapshot.page_count == 1
    assert any(item.kind == InsightKind.KEY_VALUE.value for item in snapshot.insights)
    assert not any((tmp_path / "blobs").glob("*.pdf"))


def test_understanding_transformation_reports_active_provider():
    items = compose_transformations(
        (),
        (),
        OcrStatusSnapshot("none", False, ""),
        [StubProvider("unavailable", False), StubProvider("ai-model", True)],
    )
    item = next(entry for entry in items if entry.kind == "understanding")

    assert item.available is True
    assert "ai-model" in item.label
    assert item.result_name == "understanding.json"


def test_understanding_transformation_handles_no_provider():
    items = compose_transformations(
        (), (), OcrStatusSnapshot("none", False, ""), [StubProvider("offline", False)]
    )
    item = next(entry for entry in items if entry.kind == "understanding")

    assert item.available is False
    assert item.reason == "没有可用的文档解析后端"


def test_understand_endpoint_returns_structured_response(tmp_path):
    storage = LocalFileStorage(tmp_path)
    provider = HeuristicUnderstandingProvider(PyMuPdfDocumentAnalyzer(storage))
    use_case = ParseDocumentUseCase(storage, [provider])
    payload = make_pdf(tmp_path, ("Author: Alice",))
    container = SimpleNamespace(
        upload_policy=UploadPolicy(),
        executor=ImmediateExecutor(),
        parse_document=use_case,
    )

    response = understand_document(container, [FakeUpload(payload)])

    assert isinstance(response, DocumentUnderstandingSnapshot)
    assert response.provider == "heuristic"
    assert response.insights


def test_container_wires_understanding_provider():
    with tempfile.TemporaryDirectory() as folder:
        container = Container(Settings(Path(folder) / "s", Path(folder) / "w", open_browser=False))
        try:
            assert container.api.parse_document is container.parse_document
            items = container.list_transformations.execute()
            assert any(item.kind == "understanding" for item in items)
        finally:
            container.close()


def test_openapi_exposes_understand_endpoint():
    with tempfile.TemporaryDirectory() as folder:
        app = create_app(Settings(Path(folder) / "s", Path(folder) / "w", open_browser=False))
        try:
            assert "/api/understand" in app.openapi()["paths"]
        finally:
            app.state.container.close()


def test_frontend_understand_entry():
    source = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    core = (ROOT / "web" / "core.js").read_text(encoding="utf-8")
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")

    # 类别文案在共享内核，app.js 只保留入口与事件绑定。
    assert "understanding: '文档解析'" in core
    assert "'/api/understand'" in source
    assert "understandBtn.addEventListener('click', understandDocument)" in source
    assert 'id="understand-btn"' in html
    assert 'id="understand-result"' in html


def test_large_title_in_top_band_is_not_dropped_as_header(tmp_path):
    """页顶的大字号文档标题不能被当成页眉丢弃（否则大纲/标题抽取丢根）。"""
    import pymupdf

    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 60), "Annual Report 2026", fontsize=18)
    page.insert_text((72, 140), "1. Introduction", fontsize=13)
    page.insert_text((72, 200), "Ordinary body paragraph text here.", fontsize=10)
    path = tmp_path / "title.pdf"
    document.save(path)
    document.close()

    result = HeuristicUnderstandingProvider(PyMuPdfDocumentAnalyzer()).parse(path)

    titles = [item.text for item in result.insights if item.kind is InsightKind.TITLE]
    assert any("Annual Report" in text for text in titles)


def test_small_running_header_stays_header_footer(tmp_path):
    """页顶的小字号页眉仍应判为页眉页脚，不被误认成标题。"""
    import pymupdf

    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 30), "Page 1 of 10", fontsize=9)
    page.insert_text((72, 200), "Ordinary body paragraph text here.", fontsize=12)
    path = tmp_path / "header.pdf"
    document.save(path)
    document.close()

    analysis = PyMuPdfDocumentAnalyzer().analyze(path)
    assert any(region.kind.value == "header_footer" for region in analysis.regions)
