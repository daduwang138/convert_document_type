from __future__ import annotations

import io
from datetime import datetime, timezone
from pathlib import Path

import pytest

from convert_tool.application.dto import SourceContent
from convert_tool.application.upload import store_uploads
from convert_tool.application.use_cases.understanding import ParseDocumentUseCase
from convert_tool.application.use_cases.resume import ResumeTaskUseCase
from convert_tool.config.settings import Settings, validate_understanding_endpoint
from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import (
    ConversionError,
    DomainError,
    TaskNotFoundError,
)
from convert_tool.domain.value_objects import Document, FileFormat, TaskStatus
from convert_tool.infrastructure.analysis.pdf_analysis import looks_like_formula
from convert_tool.infrastructure.converters.markup import markdown_to_html
from convert_tool.infrastructure.converters.table import (
    TableData,
    _contains,
    _mark_placeholder,
    _merge_cross_page_table_data,
)
from convert_tool.infrastructure.persistence.in_memory_task_repository import (
    InMemoryTaskRepository,
)
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from convert_tool.infrastructure.understanding.heuristic import (
    HeuristicUnderstandingProvider,
)
from convert_tool.infrastructure.understanding.http_provider import (
    HttpUnderstandingProvider,
)
from convert_tool.infrastructure.analysis.pdf_analysis import (
    PyMuPdfDocumentAnalyzer,
)

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
ROOT = Path(__file__).resolve().parents[1]
PLACEHOLDER = "【内嵌表格，已在独立工作表还原】"


def test_markdown_rejects_unsafe_link_protocols():
    for url in (
        "javascript:alert(1)",
        "data:text/html,x",
        "vbscript:msgbox(1)",
        "file:///etc/passwd",
    ):
        html = markdown_to_html(f"[click]({url})")
        assert "<a " not in html
        assert "click" in html


def test_markdown_allows_safe_links():
    for url in (
        "https://example.com/a?b=1",
        "http://example.com",
        "mailto:a@example.com",
        "/relative/path",
        "#anchor",
    ):
        assert "<a href=" in markdown_to_html(f"[click]({url})")


def test_endpoint_rejects_non_http_schemes():
    for value in ("file:///etc/passwd", "ftp://example.com/x", "//example.com", "nope"):
        with pytest.raises(ValueError, match="http/https"):
            validate_understanding_endpoint(value)


def test_endpoint_rejects_private_and_metadata_by_default():
    for value in (
        "http://127.0.0.1:9000/parse",
        "http://localhost/parse",
        "http://169.254.169.254/latest/meta-data",
        "http://10.0.0.5/parse",
        "http://192.168.1.1/parse",
        "http://metadata.google.internal/parse",
    ):
        with pytest.raises(ValueError, match="回环或内网"):
            validate_understanding_endpoint(value)


def test_endpoint_allows_public_url_and_explicit_private_opt_in(monkeypatch):
    public = "https://ai.example.com/parse"
    assert validate_understanding_endpoint(public) == public
    local = "http://127.0.0.1:11434/parse"
    assert validate_understanding_endpoint(local, allow_private=True) == local
    monkeypatch.setenv("CONVERT_UNDERSTANDING_ENDPOINT", local)
    monkeypatch.setenv("CONVERT_UNDERSTANDING_ALLOW_PRIVATE", "1")
    settings = Settings.from_env()
    assert settings.understanding_endpoint == local
    assert settings.understanding_allow_private is True


def test_fallback_does_not_swallow_business_exceptions(tmp_path):
    class Broken:
        name = "broken"
        available = True

        def parse(self, document):
            raise TaskNotFoundError("业务异常不应被吞掉")

    storage, stored = _stored(tmp_path)
    use_case = ParseDocumentUseCase(
        storage,
        [
            Broken(),
            HeuristicUnderstandingProvider(PyMuPdfDocumentAnalyzer(storage)),
        ],
    )
    with pytest.raises(TaskNotFoundError):
        use_case.execute([_source()])


def test_all_backend_failures_are_sanitized(tmp_path):
    class Broken:
        name = "broken"
        available = True

        def parse(self, document):
            raise ConversionError("/secret/blob/path and internal-url")

    storage, stored = _stored(tmp_path)
    use_case = ParseDocumentUseCase(storage, [Broken()])
    with pytest.raises(DomainError) as caught:
        use_case.execute([_source()])
    assert "secret" not in str(caught.value)
    assert "请检查配置" in str(caught.value)


def test_formula_heuristic_avoids_prose_urls_and_code():
    for text in (
        "误差 ±5% 且 a=b",
        "https://example.com/a=b&c=d",
        "x_i = a/b",
        "普通说明文字",
        "Total = ∑ revenue ± tax",
    ):
        assert looks_like_formula(text) is False


def test_formula_heuristic_keeps_real_formulas():
    for text in (
        "E = mc^2 ± 2 / x_i = y_1 ± 3",
        "∑∫ α² + β² = γ²",
        "α/β = 1",
    ):
        assert looks_like_formula(text) is True


def test_frontend_clears_stale_understanding_result():
    source = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    assert source.count("state.understanding = null;") >= 2
    assert "understandExport.disabled = true;" in source


def _stored(tmp_path: Path):
    import pymupdf

    source = tmp_path / "doc.pdf"
    document = pymupdf.open()
    document.new_page()
    document.save(source)
    document.close()
    payload = source.read_bytes()
    storage = LocalFileStorage(tmp_path)
    stored = store_uploads(
        storage, [SourceContent("doc.pdf", io.BytesIO(payload), len(payload))]
    )[0]
    return storage, stored


def _source() -> SourceContent:
    return SourceContent("doc.pdf", io.BytesIO(b"%PDF-1.4\n"), 9)


def test_resume_releases_stale_artifact_blob(tmp_path):
    storage, stored = _stored(tmp_path)
    artifact = store_uploads(
        storage, [SourceContent("art.txt", io.BytesIO(b"artifact"), 8)]
    )[0]
    task = ConversionTask.create("t1", stored, FileFormat("txt"), NOW)
    task.start(NOW)
    task.add_artifact(artifact, NOW)
    task.fail("boom", NOW)
    tasks = InMemoryTaskRepository()
    tasks.add(task)

    assert storage.exists(artifact)
    ResumeTaskUseCase(tasks, storage, lambda: NOW).execute("t1")

    assert not storage.exists(artifact)
    assert storage.exists(stored)
    assert tasks.get("t1").status is TaskStatus.PENDING


def test_malformed_insights_and_warnings_are_rejected():
    for payload in (
        {"insights": None},
        {"insights": 42},
        {"insights": "oops"},
        {"warnings": None},
        {"insights": [{}] * 2001},
    ):
        with pytest.raises(ConversionError):
            HttpUnderstandingProvider._to_result(payload)


def test_response_size_limit_is_enforced(tmp_path, monkeypatch):
    import convert_tool.infrastructure.understanding.http_provider as module

    storage, stored = _stored(tmp_path)
    monkeypatch.setattr(module, "MAX_RESPONSE_BYTES", 8)

    class Huge:
        def read(self, limit=None):
            return b"x" * 32

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    class Opener:
        def open(self, request, timeout=None):
            return Huge()

    monkeypatch.setattr(
        module.urllib.request, "build_opener", lambda *a, **k: Opener()
    )
    with pytest.raises(ConversionError, match="响应过大"):
        HttpUnderstandingProvider("https://ai.example.com/parse", storage).parse(
            stored
        )


def test_request_size_limit_is_enforced(tmp_path, monkeypatch):
    import convert_tool.infrastructure.understanding.http_provider as module

    storage, stored = _stored(tmp_path)
    monkeypatch.setattr(module, "MAX_REQUEST_BYTES", 8)
    with pytest.raises(ConversionError, match="过大"):
        HttpUnderstandingProvider("https://ai.example.com/parse", storage).parse(
            stored
        )


def test_nested_placeholder_matches_normalized_tokens():
    parent = TableData(values=[["a", "b"], ["c", "n1  n2 ; n3-n4"]])
    nested = TableData(values=[["n1", "n2"], ["n3", "n4"]])

    updated = _mark_placeholder(parent, nested)

    assert updated.values[1] == ["c", PLACEHOLDER]


def test_cross_page_merge_skips_mixed_nested_flags():
    first = TableData(values=[["H"], ["a"]], nested=False)
    second = TableData(values=[["H"], ["b"]], nested=True)

    merged = _merge_cross_page_table_data([(0, first), (1, second)])

    assert len(merged) == 2


def test_contains_uses_relative_tolerance():
    assert _contains((0.0, 0.0, 1000.0, 1000.0), (2.0, 2.0, 998.0, 998.0))
    assert not _contains((0.0, 0.0, 10.0, 10.0), (50.0, 50.0, 60.0, 60.0))
