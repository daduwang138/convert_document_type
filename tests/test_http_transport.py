from __future__ import annotations

import base64
import http.client
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from convert_tool.application.dto import SourceContent
from convert_tool.application.upload import store_uploads
from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import InsightKind
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from convert_tool.infrastructure.understanding.http_provider import (
    HttpUnderstandingProvider,
)

ENDPOINT = "http://ai.local/parse"

PAYLOAD = {
    "page_count": 3,
    "provider": "vision-model",
    "summary": "端到端协议栈验证",
    "insights": [
        {"kind": "title", "text": "Chapter One", "page": 1},
        {"kind": "key_value", "text": "Author: Ada", "page": 2,
         "key": "Author", "value": "Ada"},
    ],
    "warnings": [],
}


class FakeSocket:
    def __init__(self, data: bytes) -> None:
        self._stream = io.BytesIO(data)

    def makefile(self, *args, **kwargs):
        return self._stream


class MemoryHTTPConnection:
    """只替换最底层 TCP：让 urllib / HTTPHandler / HTTPResponse 真实运行。"""

    last: SimpleNamespace | None = None
    status = "200 OK"
    body = b"{}"
    debuglevel = 0
    default_port = 80
    response_class = http.client.HTTPResponse

    def __init__(self, host, port=None, timeout=None, **kwargs) -> None:
        self.host, self.port, self.timeout = host, port, timeout
        self.sock = None

    def set_debuglevel(self, level) -> None:
        self.debuglevel = level

    def request(self, method, url, body=None, headers=None, *, encode_chunked=False):
        MemoryHTTPConnection.last = SimpleNamespace(
            method=method,
            url=url,
            body=body,
            headers={str(k).lower(): str(v) for k, v in (headers or {}).items()},
        )

    def getresponse(self):
        payload = MemoryHTTPConnection.body
        raw = (
            f"HTTP/1.1 {MemoryHTTPConnection.status}\r\n"
            "Content-Type: application/json\r\n"
            f"Content-Length: {len(payload)}\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii") + payload
        response = http.client.HTTPResponse(FakeSocket(raw))
        response.begin()
        return response

    def close(self) -> None:
        return


MemoryHTTPConnection._get_content_length = staticmethod(
    http.client.HTTPConnection._get_content_length
)


@pytest.fixture
def transport(monkeypatch):
    MemoryHTTPConnection.last = None
    MemoryHTTPConnection.status = "200 OK"
    MemoryHTTPConnection.body = b"{}"
    monkeypatch.setattr(http.client, "HTTPConnection", MemoryHTTPConnection)
    return MemoryHTTPConnection


def stored_document(tmp_path: Path):
    import pymupdf

    source = tmp_path / "doc.pdf"
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 100), "Chapter One", fontsize=12)
    document.save(source)
    document.close()
    payload = source.read_bytes()
    storage = LocalFileStorage(tmp_path)
    stored = store_uploads(
        storage, [SourceContent("doc.pdf", io.BytesIO(payload), len(payload))]
    )[0]
    return storage, stored, payload


def test_full_urllib_stack_serializes_request_and_parses_response(tmp_path, transport):
    transport.body = json.dumps(PAYLOAD, ensure_ascii=False).encode("utf-8")
    storage, stored, payload = stored_document(tmp_path)
    provider = HttpUnderstandingProvider(
        ENDPOINT, storage, api_key="token-42", timeout=9.0
    )

    result = provider.parse(stored)

    assert result.provider == "vision-model"
    assert result.page_count == 3
    assert result.insights[0].kind is InsightKind.TITLE
    assert result.insights[1].value == "Ada"

    sent = transport.last
    assert sent is not None
    assert sent.method == "POST"
    assert sent.url == "/parse"
    assert sent.headers["content-type"] == "application/json"
    assert sent.headers["authorization"] == "Bearer token-42"
    assert sent.headers["host"] == "ai.local"
    assert int(sent.headers["content-length"]) == len(sent.body)
    body = json.loads(sent.body.decode("utf-8"))
    assert body["filename"] == stored.name
    assert base64.b64decode(body["content_base64"]) == payload


def test_http_error_status_through_real_stack(tmp_path, transport):
    transport.status = "503 Service Unavailable"
    transport.body = b'{"error": "busy"}'
    storage, stored, _ = stored_document(tmp_path)

    with pytest.raises(ConversionError, match="不可用"):
        HttpUnderstandingProvider(ENDPOINT, storage, timeout=2.0).parse(stored)


def test_malformed_json_through_real_stack(tmp_path, transport):
    transport.body = b"<html>not json</html>"
    storage, stored, _ = stored_document(tmp_path)

    with pytest.raises(ConversionError, match="非法 JSON"):
        HttpUnderstandingProvider(ENDPOINT, storage).parse(stored)
