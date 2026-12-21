"""同步 OCR/分析路由：在线程外等待闸门测试 + 异步路由集成。"""

from __future__ import annotations

import inspect

from fastapi.testclient import TestClient

from convert_tool.interfaces.http import routers
from convert_tool.interfaces.http.app import create_app
from tests.conftest import settings_for


def _pdf_bytes() -> bytes:
    import pymupdf

    document = pymupdf.open()
    document.new_page().insert_text((72, 72), "content line")
    data = document.tobytes()
    document.close()
    return data


def test_ocr_routes_are_async_offloaded():
    assert inspect.iscoroutinefunction(routers.analyze_document)
    assert inspect.iscoroutinefunction(routers.run_ocr)
    source = inspect.getsource(routers.analyze_document)
    assert "asyncio.to_thread" in source
    assert "asyncio.to_thread" in inspect.getsource(routers.run_ocr)


def test_analyze_route_works_through_test_client(tmp_path):
    app = create_app(settings_for(tmp_path))
    with TestClient(app, base_url="http://127.0.0.1") as client:
        response = client.post(
            "/api/ocr/analyze",
            files={"files": ("a.pdf", _pdf_bytes(), "application/pdf")},
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["page_count"] == 1
    assert payload["needs_ocr"] is False
