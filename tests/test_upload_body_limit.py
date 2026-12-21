"""分块上传限额：ASGI 层按实际接收字节计数，超限立即 413。"""

from __future__ import annotations

import asyncio
import json

from starlette.middleware.base import BaseHTTPMiddleware

from convert_tool.interfaces.http.app import (
    UploadBodyLimitMiddleware,
    create_app,
)
from tests.conftest import settings_for

SCOPE = {
    "type": "http",
    "http_version": "1.1",
    "method": "POST",
    "scheme": "http",
    "path": "/api/conversions",
    "raw_path": b"/api/conversions",
    "query_string": b"",
    "headers": [],
    "client": ("127.0.0.1", 12345),
    "server": ("testserver", 80),
}


async def _ok_app(scope, receive, send):
    while True:
        message = await receive()
        if message["type"] == "http.disconnect" or not message.get("more_body"):
            break
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"ok"})


def _run(limit_bytes: int, chunks: list[bytes], scope: dict | None = None):
    sent: list[dict] = []
    messages = iter(
        [
            {"type": "http.request", "body": chunk, "more_body": index < len(chunks) - 1}
            for index, chunk in enumerate(chunks)
        ]
    )

    async def receive():
        try:
            return next(messages)
        except StopIteration:
            return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)

    app = UploadBodyLimitMiddleware(_ok_app, limit_bytes=limit_bytes, max_batch_mb=5)
    asyncio.run(app(scope or dict(SCOPE), receive, send))
    return sent


def test_chunked_body_over_limit_is_rejected_with_413():
    sent = _run(15, [b"x" * 10, b"x" * 10, b"x" * 10])

    start = next(message for message in sent if message["type"] == "http.response.start")
    assert start["status"] == 413
    headers = {key.lower(): value for key, value in start["headers"]}
    assert b"x-request-id" in headers
    body = b"".join(
        message.get("body", b"") for message in sent if message["type"] == "http.response.body"
    )
    payload = json.loads(body)
    assert payload["error"]["code"] == "upload_too_large"
    assert "5 MB" in payload["detail"]
    assert not any(message.get("status") == 200 for message in sent)


def test_body_within_limit_passes_through():
    sent = _run(15, [b"x" * 5, b"x" * 10])

    start = next(message for message in sent if message["type"] == "http.response.start")
    assert start["status"] == 200
    body = b"".join(
        message.get("body", b"") for message in sent if message["type"] == "http.response.body"
    )
    assert body == b"ok"


def test_non_api_path_is_not_limited():
    scope = {**SCOPE, "path": "/static/upload"}
    sent = _run(5, [b"x" * 100], scope=scope)

    start = next(message for message in sent if message["type"] == "http.response.start")
    assert start["status"] == 200


def test_get_request_is_not_limited():
    scope = {**SCOPE, "method": "GET", "path": "/api/tasks"}
    sent = _run(5, [b"x" * 100], scope=scope)

    start = next(message for message in sent if message["type"] == "http.response.start")
    assert start["status"] == 200


def test_middleware_is_installed_inside_observability_middleware(tmp_path):
    app = create_app(settings_for(tmp_path))
    classes = [middleware.cls for middleware in app.user_middleware]
    assert BaseHTTPMiddleware in classes
    assert UploadBodyLimitMiddleware in classes
    assert classes.index(BaseHTTPMiddleware) < classes.index(UploadBodyLimitMiddleware)
