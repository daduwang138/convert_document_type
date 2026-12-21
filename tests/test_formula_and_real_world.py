from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from convert_tool.config.settings import Settings
from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.analysis.pdf_analysis import PyMuPdfDocumentAnalyzer
from convert_tool.infrastructure.analysis.recognizers import (
    FormulaRecognitionChain,
    HeuristicFormulaRecognizer,
    HttpFormulaRecognizer,
    InProcessPix2TexRecognizer,
    WindowsOcrFormulaRecognizer,
    _looks_like_image_formula,
    _normalise_ocr_formula,
    reset_pix2tex_model,
)
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.pdf import PdfToTextConverter
from convert_tool.infrastructure.converters.table import PdfToXlsxConverter
from convert_tool.infrastructure.ocr.windows_engine import (
    WindowsMediaOcrEngine,
    windows_ocr_runtime,
)
from convert_tool.interfaces.http.container import Container
from tests.conftest import ROOT
from tests.fixtures.eval_samples import make_realistic_report_pdf

REAL_PDF = ROOT / "tests" / "fixtures" / "real_world" / "pdflatex-image.pdf"
if str(ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(ROOT / "tools"))


def test_heuristic_backend_contract():
    backend = HeuristicFormulaRecognizer()

    assert backend.available is True
    assert r"\pm" in backend.recognize(text="E = mc^2 ± 2")
    assert backend.recognize(image=b"png") == ""


def test_ocr_helpers_are_conservative():
    assert _looks_like_image_formula("E = mcA2 + / · 2") is True
    assert _looks_like_image_formula("Chapter 1 = Introduction") is False
    assert _looks_like_image_formula("Total = 123") is False
    assert _looks_like_image_formula("中文说明 = 内容") is False
    assert _normalise_ocr_formula("mcA2 + xyA3") == "mc^2 + xy^3"


def test_windows_ocr_backend_filters_prose_and_uses_formula():
    class StubEngine:
        status = SimpleNamespace(available=True)
        lines = ("E = mcA2 + / · 2",)

        def recognize_image_text(self, image):
            return self.lines

    backend = WindowsOcrFormulaRecognizer(StubEngine())
    assert r"mc^{2}" in backend.recognize(image=b"png")
    assert backend.recognize() == ""

    StubEngine.lines = ("Chapter 1 = Introduction",)
    assert backend.recognize(image=b"png") == ""


def test_chain_falls_through_failed_backend():
    class Broken:
        name = "broken"
        priority = 1
        available = True

        def recognize(self, text="", image=None):
            raise RuntimeError("backend down")

    class Working:
        name = "working"
        priority = 2
        available = True

        def recognize(self, text="", image=None):
            return r"\alpha^{2}" if text else ""

    chain = FormulaRecognitionChain([Broken(), Working()])

    assert chain.backend_names == ("broken", "working")
    assert chain.recognize(text="x") == (r"\alpha^{2}", "working")


def test_http_backend_posts_expected_payload(monkeypatch):
    import convert_tool.infrastructure.analysis.recognizers as module

    captured = []

    class Response:
        def read(self, limit=None):
            return json.dumps({"latex": r"\frac{a}{b}"}).encode()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class Opener:
        def open(self, request, timeout=None):
            captured.append((request, timeout))
            return Response()

    monkeypatch.setattr(module.urllib.request, "build_opener", lambda *a, **k: Opener())
    # 单元测试不查真实 DNS：域名解析复核在下面的用例里单独覆盖。
    monkeypatch.setattr(module, "resolves_to_private_address", lambda url, **kwargs: False)
    backend = HttpFormulaRecognizer(
        "https://formula.example.com/parse", api_key="secret", timeout=4.0
    )

    assert backend.recognize(text="a/b", image=b"png") == r"\frac{a}{b}"
    request, timeout = captured[0]
    assert request.full_url == "https://formula.example.com/parse"
    assert request.get_header("Authorization") == "Bearer secret"
    assert timeout == 4.0
    payload = json.loads(request.data.decode())
    assert payload["text"] == "a/b"
    assert payload["image_base64"] == "cG5n"


def test_http_backend_degrades_on_bad_responses(monkeypatch):
    import convert_tool.infrastructure.analysis.recognizers as module

    class Response:
        def __init__(self, body):
            self._body = body

        def read(self, limit=None):
            return self._body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    bodies = (b"<html>", b'"string"', b'{"latex": 42}')

    class Opener:
        def open(self, request, timeout=None):
            return Response(bodies[len(calls) - 1])

    calls: list[int] = []
    monkeypatch.setattr(module.urllib.request, "build_opener", lambda *a, **k: Opener())
    monkeypatch.setattr(module, "resolves_to_private_address", lambda url, **kwargs: False)
    backend = HttpFormulaRecognizer("https://formula.example.com/parse")
    for index in range(len(bodies)):
        calls.append(index)
        assert backend.recognize(text="x") == ""


def test_http_backend_refuses_endpoint_resolving_to_private_address(monkeypatch):
    import convert_tool.infrastructure.analysis.recognizers as module

    opened = []
    monkeypatch.setattr(
        module.urllib.request, "build_opener", lambda *a, **k: SimpleNamespace(open=opened.append)
    )
    monkeypatch.setattr(module, "resolves_to_private_address", lambda url, **kwargs: True)

    backend = module.HttpFormulaRecognizer("https://rebind.example.com/parse", api_key="secret")

    # 启动校验只看字面量；域名解析到内网时不得把（带密钥的）请求发出去。
    assert backend.recognize(text="x") == ""
    assert opened == []


def test_http_backend_does_not_follow_redirects():
    import urllib.request

    from convert_tool.infrastructure.analysis.recognizers import _NoRedirectHandler

    request = urllib.request.Request("https://formula.example.com/parse", method="POST")
    with pytest.raises(urllib.error.HTTPError) as raised:
        _NoRedirectHandler().redirect_request(
            request, None, 302, "Found", {}, "http://169.254.169.254/latest/meta-data"
        )
    assert raised.value.code == 302

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirectHandler())
    handlers = [type(handler) for handler in opener.handlers]
    assert _NoRedirectHandler in handlers
    assert urllib.request.HTTPRedirectHandler not in handlers


def test_private_address_detection_uses_every_dns_record(monkeypatch):
    import socket

    import convert_tool.config.settings as settings_module

    def answers(*records):
        return lambda host, port: [(None, None, None, "", (record, 0)) for record in records]

    monkeypatch.setattr(settings_module.socket, "getaddrinfo", answers("93.184.216.34"))
    public = settings_module.resolves_to_private_address("https://formula.example.com")
    monkeypatch.setattr(settings_module.socket, "getaddrinfo", answers("93.184.216.34", "10.0.0.5"))
    mixed = settings_module.resolves_to_private_address("https://formula.example.com")

    def offline(host, port):
        raise socket.gaierror("name or service not known")

    monkeypatch.setattr(settings_module.socket, "getaddrinfo", offline)

    assert public is False
    assert mixed is True  # 任一记录落在内网即拒绝
    # 默认解析失败交给请求本身的失败与熔断处理；请求侧启用 fail-closed。
    assert settings_module.resolves_to_private_address("https://formula.example.com") is False
    assert (
        settings_module.resolves_to_private_address(
            "https://formula.example.com", unresolvable_as_private=True
        )
        is True
    )


def test_settings_validates_formula_endpoint(monkeypatch):
    monkeypatch.setenv("CONVERT_FORMULA_ENDPOINT", "http://127.0.0.1:5000/f")
    with pytest.raises(ValueError, match="回环或内网"):
        Settings.from_env()
    monkeypatch.setenv("CONVERT_FORMULA_ALLOW_PRIVATE", "1")
    settings = Settings.from_env()
    assert settings.formula_endpoint == "http://127.0.0.1:5000/f"
    assert settings.formula_timeout == 10.0


def test_container_wires_formula_backends():
    import tempfile

    root = Path(tempfile.mkdtemp())
    container = Container(Settings(root / "s", root / "w", open_browser=False))
    try:
        names = container.analyze_document._analyzer._formulas.backend_names
        assert "heuristic" in names
        assert "windows-ocr" in names
    finally:
        container.close()


def _formula_image_pdf(path: Path) -> None:
    import pymupdf

    scratch = pymupdf.open()
    page = scratch.new_page(width=260, height=70)
    page.insert_text((12, 45), "E = mc^2 +/- 2", fontsize=22)
    image = page.get_pixmap(matrix=pymupdf.Matrix(3, 3), alpha=False).tobytes("png")
    scratch.close()
    document = pymupdf.open()
    target = document.new_page(width=420, height=300)
    target.insert_image(pymupdf.Rect(50, 80, 310, 150), stream=image)
    target.insert_text((50, 200), "Plain caption text", fontsize=11)
    document.save(path)
    document.close()


@pytest.mark.skipif(not windows_ocr_runtime()[0], reason="本机无 Windows OCR 运行时")
def test_real_image_formula_produces_region(tmp_path):
    path = tmp_path / "image_formula.pdf"
    _formula_image_pdf(path)
    chain = FormulaRecognitionChain(
        [
            HeuristicFormulaRecognizer(),
            WindowsOcrFormulaRecognizer(WindowsMediaOcrEngine()),
        ]
    )
    analysis = PyMuPdfDocumentAnalyzer(None, chain).analyze(path)
    formulas = [region for region in analysis.regions if region.kind.value == "formula"]

    assert len(formulas) == 1
    assert "windows-ocr" in formulas[0].note
    assert "LaTeX 候选" in formulas[0].note


def test_real_pdflatex_sample_is_readable_and_analysed(tmp_path):
    import pymupdf

    payload = REAL_PDF.read_bytes()
    assert payload.startswith(b"%PDF")
    document = pymupdf.open(stream=payload, filetype="pdf")
    assert document.page_count == 1
    assert sum(len(page.get_images(full=True)) for page in document) >= 1
    document.close()

    analysis = PyMuPdfDocumentAnalyzer().analyze(REAL_PDF)
    kinds = {region.kind.value for region in analysis.regions}
    assert analysis.page_count == 1
    assert analysis.text_pages == 1
    assert "text" in kinds
    assert len(analysis.blocks) > 0


@pytest.mark.skipif(not windows_ocr_runtime()[0], reason="本机无 Windows OCR 运行时")
def test_real_pdflatex_image_is_not_a_false_formula():
    chain = FormulaRecognitionChain(
        [
            HeuristicFormulaRecognizer(),
            WindowsOcrFormulaRecognizer(WindowsMediaOcrEngine()),
        ]
    )
    analysis = PyMuPdfDocumentAnalyzer(None, chain).analyze(REAL_PDF)

    assert all(region.kind.value != "formula" for region in analysis.regions)


def test_realistic_report_baseline(tmp_path):
    pytest.importorskip("openpyxl")
    from openpyxl import load_workbook

    source = tmp_path / "report.pdf"
    target_text = tmp_path / "report.txt"
    target_xlsx = tmp_path / "report.xlsx"
    expected = make_realistic_report_pdf(source)

    analysis = PyMuPdfDocumentAnalyzer().analyze(source)
    kinds = {region.kind.value for region in analysis.regions}
    assert analysis.page_count == expected["page_count"]
    assert set(expected["expected_regions"]) <= kinds

    PdfToTextConverter().convert(
        ConversionContext(
            key=ConversionKey(FileFormat("pdf"), FileFormat("txt")),
            source_path=source,
            target_path=target_text,
        )
    )
    text = target_text.read_text(encoding="utf-8")
    for fragment in expected["expected_text_fragments"]:
        assert fragment in text

    PdfToXlsxConverter().convert(
        ConversionContext(
            key=ConversionKey(FileFormat("pdf"), FileFormat("xlsx")),
            source_path=source,
            target_path=target_xlsx,
        )
    )
    workbook = load_workbook(target_xlsx)
    assert len(workbook.sheetnames) == 1
    matrix = [
        ["" if cell.value is None else str(cell.value) for cell in row]
        for row in workbook.active.iter_rows()
    ]
    assert matrix == expected["expected_table"]


def _formula_png() -> bytes:
    import pymupdf

    document = pymupdf.open()
    page = document.new_page(width=460, height=110)
    page.insert_text((18, 72), "E = mc^2", fontsize=30)
    payload = page.get_pixmap(matrix=pymupdf.Matrix(2.5, 2.5), alpha=False).tobytes("png")
    document.close()
    return payload


def test_formula_service_parse_image_returns_latex():
    pytest.importorskip("pix2tex")
    import formula_service
    from pix2tex.cli import LatexOCR

    latex = formula_service.parse_image(LatexOCR(), _formula_png())

    assert "E" in latex


def test_in_process_backend_available_with_pix2tex():
    pytest.importorskip("pix2tex")
    backend = InProcessPix2TexRecognizer()

    assert backend.name == "pix2tex"
    assert backend.available is True
    assert backend.recognize(text="x") == ""


def test_in_process_backend_recognises_formula():
    pytest.importorskip("pix2tex")
    backend = InProcessPix2TexRecognizer()

    latex = backend.recognize(image=_formula_png())

    assert "E" in latex


def test_in_process_backend_loads_model_once(monkeypatch):
    pytest.importorskip("pix2tex")
    import sys
    import types

    calls: list[object] = []

    class Stub:
        def __call__(self, image):
            calls.append(image)
            return r"\alpha^2"

    fake = types.ModuleType("pix2tex.cli")
    fake.LatexOCR = Stub
    monkeypatch.setitem(sys.modules, "pix2tex.cli", fake)
    reset_pix2tex_model()
    try:
        backend = InProcessPix2TexRecognizer()
        image = _formula_png()

        assert backend.recognize(image=image) == r"\alpha^2"
        first = backend._model_instance()
        assert backend.recognize(image=image) == r"\alpha^2"
        assert backend._model_instance() is first
        assert len(calls) == 2
    finally:
        reset_pix2tex_model()


def test_container_wires_in_process_backend():
    pytest.importorskip("pix2tex")
    import tempfile

    root = Path(tempfile.mkdtemp())
    container = Container(Settings(root / "s", root / "w", open_browser=False))
    try:
        names = container.analyze_document._analyzer._formulas.backend_names
        assert "pix2tex" in names
    finally:
        container.close()


def test_http_model_precedes_in_process_backend():
    assert HttpFormulaRecognizer.priority < InProcessPix2TexRecognizer.priority


def test_formula_endpoint_error_names_its_own_variable(monkeypatch):
    monkeypatch.setenv("CONVERT_FORMULA_ENDPOINT", "http://127.0.0.1:1234/f")

    with pytest.raises(ValueError, match="CONVERT_FORMULA_ENDPOINT"):
        Settings.from_env()


def test_image_formula_detection_rejects_plain_caption():
    assert _looks_like_image_formula("Model A1 = v2 (x2)") is False
    assert _looks_like_image_formula("E = mcA2 + / · 2") is True


def test_ocr_normalise_preserves_english_words():
    assert _normalise_ocr_formula("BetaA1") == "BetaA1"
    assert _normalise_ocr_formula("mcA2") == "mc^2"
