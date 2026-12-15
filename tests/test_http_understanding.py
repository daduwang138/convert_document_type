from __future__ import annotations

import base64
import io
import json
import tempfile
import urllib.error
from pathlib import Path

import pytest

from convert_tool.application.dto import SourceContent
from convert_tool.application.upload import store_uploads
from convert_tool.application.use_cases.understanding import ParseDocumentUseCase
from convert_tool.config.settings import Settings
from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import InsightKind
from convert_tool.infrastructure.analysis.pdf_analysis import PyMuPdfDocumentAnalyzer
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from convert_tool.infrastructure.understanding.heuristic import (
    HeuristicUnderstandingProvider,
)
from convert_tool.infrastructure.understanding.http_provider import (
    HttpUnderstandingProvider,
)
from convert_tool.interfaces.http.container import Container
from tests.conftest import ROOT

ENDPOINT = "http://127.0.0.1:9000/parse"

RESPONSE = {
    "page_count": 2,
    "provider": "model-v2",
    "summary": "AI 解析摘要",
    "insights": [
        {
            "kind": "key_value",
            "text": "Author: Alice",
            "page": 1,
            "bbox": [10, 20, 30, 40],
            "key": "Author",
            "value": "Alice",
            "note": "高置信度",
        },
        {"kind": "unknown_kind", "text": "plain", "page": 0},
    ],
    "warnings": ["第 2 页需人工复核"],
}


class FakeResponse:
    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self, limit: int | None = None) -> bytes:
        return self._body if limit is None else self._body[:limit]

    def __enter__(self):
        return self

    def __exit__(self, *args) -> bool:
        return False


def install_fake_http(
    monkeypatch, body: bytes | None = None, error: Exception | None = None
) -> list:
    """替换 opener：本环境禁止回环 TCP，用确定性契约替代真实 HTTP stub 服务。"""
    import convert_tool.infrastructure.understanding.http_provider as module

    captured: list = []

    class Opener:
        def open(self, request, timeout=None):
            captured.append((request, timeout))
            if error is not None:
                raise error
            return FakeResponse(body or b"{}")

    monkeypatch.setattr(module.urllib.request, "build_opener", lambda *a, **k: Opener())
    return captured


def make_pdf(path: Path) -> bytes:
    import pymupdf

    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 100), "Author: Alice", fontsize=12)
    document.save(path)
    document.close()
    return path.read_bytes()


def stored_document(tmp_path: Path):
    storage = LocalFileStorage(tmp_path)
    source = tmp_path / "doc.pdf"
    payload = make_pdf(source)
    stored = store_uploads(storage, [SourceContent("doc.pdf", io.BytesIO(payload), len(payload))])[
        0
    ]
    return storage, stored, payload


def test_provider_is_available_only_with_endpoint(tmp_path):
    storage = LocalFileStorage(tmp_path)

    assert HttpUnderstandingProvider("", storage).available is False
    assert HttpUnderstandingProvider(ENDPOINT, storage).available is True


def test_parse_posts_document_and_maps_response(tmp_path, monkeypatch):
    captured = install_fake_http(monkeypatch, body=json.dumps(RESPONSE).encode("utf-8"))
    storage, stored, payload = stored_document(tmp_path)
    provider = HttpUnderstandingProvider(ENDPOINT, storage, api_key="secret", timeout=7.0)

    result = provider.parse(stored)

    assert result.provider == "model-v2"
    assert result.page_count == 2
    assert result.warnings == ("第 2 页需人工复核",)
    assert result.insights[0].kind is InsightKind.KEY_VALUE
    assert result.insights[0].bbox == (10.0, 20.0, 30.0, 40.0)
    assert result.insights[0].key == "Author"
    assert result.insights[1].kind is InsightKind.PARAGRAPH

    request, timeout = captured[0]
    assert request.full_url == ENDPOINT
    assert request.get_method() == "POST"
    assert request.get_header("Authorization") == "Bearer secret"
    assert timeout == 7.0
    body = json.loads(request.data.decode("utf-8"))
    assert body["filename"] == stored.name
    assert base64.b64decode(body["content_base64"]) == payload


def test_malformed_json_is_reported(tmp_path, monkeypatch):
    install_fake_http(monkeypatch, body=b"not-json")
    storage, stored, _ = stored_document(tmp_path)

    with pytest.raises(ConversionError, match="非法 JSON"):
        HttpUnderstandingProvider(ENDPOINT, storage).parse(stored)


def test_service_failure_is_a_conversion_error(tmp_path, monkeypatch):
    install_fake_http(monkeypatch, error=urllib.error.URLError("service down"))
    storage, stored, _ = stored_document(tmp_path)

    with pytest.raises(ConversionError, match="不可用"):
        HttpUnderstandingProvider(ENDPOINT, storage, timeout=1.0).parse(stored)


def test_use_case_falls_back_to_local_and_records_warning(tmp_path, monkeypatch):
    install_fake_http(monkeypatch, error=urllib.error.URLError("service down"))
    source = tmp_path / "doc.pdf"
    payload = make_pdf(source)
    storage = LocalFileStorage(tmp_path)
    remote = HttpUnderstandingProvider(ENDPOINT, storage, timeout=1.0)
    local = HeuristicUnderstandingProvider(PyMuPdfDocumentAnalyzer(storage))
    use_case = ParseDocumentUseCase(storage, [remote, local])

    snapshot = use_case.execute([SourceContent("doc.pdf", io.BytesIO(payload), len(payload))])

    assert snapshot.provider == "heuristic"
    assert any("回退到 heuristic" in item for item in snapshot.warnings)


def test_settings_reads_understanding_configuration(monkeypatch):
    public = "https://ai.example.com/parse"
    monkeypatch.setenv("CONVERT_UNDERSTANDING_ENDPOINT", public)
    monkeypatch.setenv("CONVERT_UNDERSTANDING_API_KEY", "key")
    monkeypatch.setenv("CONVERT_UNDERSTANDING_TIMEOUT", "5")

    settings = Settings.from_env()

    assert settings.understanding_endpoint == public
    assert settings.understanding_api_key == "key"
    assert settings.understanding_timeout == 5.0
    assert settings.understanding_allow_private is False


def test_container_prefers_configured_http_backend():
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        container = Container(
            Settings(
                root / "s",
                root / "w",
                open_browser=False,
                understanding_endpoint=ENDPOINT,
            )
        )
        try:
            providers = container.parse_document._providers
            assert isinstance(providers[0], HttpUnderstandingProvider)
            # PDF 链：外部 AI → 启发式；DOCX 由独立后端处理，追加在末尾。
            assert isinstance(providers[1], HeuristicUnderstandingProvider)
            assert providers[-1].formats == ("docx",)
            labels = [
                item.label
                for item in container.list_transformations.execute()
                if item.kind == "understanding"
            ]
            assert any("http-ai" in label for label in labels)
        finally:
            container.close()


def test_frontend_review_export_is_wired():
    source = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")

    # 解析结果必须连文件指纹一起存：只有 source_name 无法判断结果是否属于当前文件，
    # 会导致「解析 A、下载到 B 的内容」。
    assert "source_key: sourceKey" in source
    assert "source_key !== parseFileKey(state.parseFile)" in source
    assert "review_notes: understandNotes.value.trim()" in source
    assert "understanding.json" in source
    assert "understandExport.addEventListener('click', exportUnderstanding)" in source
    assert "insightsToMarkdown" in source
    assert "/api/understand/export" in source
    assert 'id="understand-notes"' in html
    assert 'id="understand-export"' in html
    assert 'id="understand-export-md"' in html
    assert 'id="understand-export-docx"' in html


def test_oversized_document_is_rejected_before_read():
    from convert_tool.domain.value_objects import Document, FileFormat
    from convert_tool.infrastructure.understanding.http_provider import (
        MAX_REQUEST_BYTES,
    )

    class CountingStorage:
        def __init__(self) -> None:
            self.reads = 0

        def read_bytes(self, document):
            self.reads += 1
            return b""

    storage = CountingStorage()
    provider = HttpUnderstandingProvider(ENDPOINT, storage)  # type: ignore[arg-type]
    document = Document("f" * 32, "big.pdf", FileFormat("pdf"), MAX_REQUEST_BYTES * 2)

    with pytest.raises(ConversionError, match="过大"):
        provider.parse(document)

    assert storage.reads == 0


def test_storage_error_is_wrapped_as_conversion_error():
    from convert_tool.domain.exceptions import StorageError
    from convert_tool.domain.value_objects import Document, FileFormat

    class FailingStorage:
        def read_bytes(self, document):
            raise StorageError("磁盘读取失败", path="broken.pdf")

    provider = HttpUnderstandingProvider(ENDPOINT, FailingStorage())  # type: ignore[arg-type]
    document = Document("f" * 32, "ok.pdf", FileFormat("pdf"), 100)

    with pytest.raises(ConversionError, match="无法读取"):
        provider.parse(document)
