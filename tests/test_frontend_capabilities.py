from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from convert_tool.config.settings import Settings
from convert_tool.interfaces.http.container import Container
from convert_tool.interfaces.http.routers import (
    list_capabilities,
    list_operations,
    list_transformations,
    ocr_status,
)

ROOT = Path(__file__).resolve().parents[1]


def settings_for(tmp_path: Path) -> Settings:
    return Settings(
        storage_dir=tmp_path / "storage",
        web_dir=tmp_path / "web",
        open_browser=False,
    )


def run_harness() -> dict:
    if shutil.which("node") is None:
        pytest.skip("Node.js 不可用")
    harness = ROOT / "tests" / "fixtures" / "capability_view_harness.js"
    completed = subprocess.run(
        ["node", str(harness)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=True,
    )
    return json.loads(completed.stdout.strip().splitlines()[-1])


def test_frontend_renders_unified_capability_view():
    payload = run_harness()

    assert payload["fetchCalls"] == ["/api/transformations"]
    assert payload["capabilitiesLoaded"] is True
    assert payload["kinds"] == ["conversion", "operation", "ocr"]
    assert payload["capabilityCount"] == 1
    assert payload["operationCount"] == 1
    assert payload["resultName"] == "merged.pdf"
    assert payload["operationOptions"] == ["merge_pdf"]
    assert "缺少运行时" in payload["ocrText"]

    rows = payload["matrixRows"]
    assert [row[0] for row in rows] == ["格式转换", "文档操作", "OCR"]
    assert rows[0][5] == "可用"
    assert rows[1][1] == "—"
    assert rows[2][5] == "缺少运行时"
    assert payload["pollDelays"] == [800, 1600, 3200, 6400, 8000, 8000]
    assert payload["maxPollFailures"] == 8
    assert payload["pollFailures"] == 0
    assert payload["taskButtons"] == ["取消"]
    assert payload["understandingInitial"] is None
    assert payload["exportDisabled"] is True


def test_frontend_no_longer_fetches_legacy_capability_endpoints():
    content = (ROOT / "web" / "app.js").read_text(encoding="utf-8")

    assert "fetch('/api/transformations')" in content
    assert "fetch('/api/capabilities')" not in content
    assert "fetch('/api/ocr/status')" not in content
    assert "state.operations = await response.json()" not in content
    assert "for (const item of state.transformations)" in content
    assert "splitCapabilityView" in content
    assert "KIND_LABEL" in content


def test_matrix_header_has_category_column():
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert "<th>类别</th>" in html
    assert html.count("<th>") == 6


def test_transformation_endpoint_carries_operation_result_name(tmp_path):
    container = Container(settings_for(tmp_path))
    try:
        items = list_transformations(container)
    finally:
        container.close()

    assert {item.kind for item in items} == {
        "conversion", "operation", "ocr", "understanding"
    }
    operations = [item for item in items if item.kind == "operation"]
    assert operations
    assert all(item.result_name for item in operations)
    merged = next(item for item in operations if item.identifier == "merge_pdf")
    assert merged.result_name == "merged.pdf"
    assert all(item.result_name is None for item in items if item.kind == "conversion")


def test_legacy_capability_endpoints_remain_available(tmp_path):
    container = Container(settings_for(tmp_path))
    try:
        assert list_capabilities(container)
        assert list_operations(container)
        assert ocr_status(container).available in (True, False)
    finally:
        container.close()
