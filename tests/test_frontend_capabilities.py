from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from convert_tool.interfaces.http.container import Container
from convert_tool.interfaces.http.routers import list_transformations
from tests.conftest import ROOT, settings_for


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

    assert "/api/transformations" in payload["fetchCalls"]
    assert "/api/tasks" in payload["fetchCalls"]
    assert payload["capabilitiesLoaded"] is True
    assert payload["kinds"] == ["conversion", "operation", "ocr"]
    assert payload["capabilityCount"] == 1
    assert payload["operationCount"] == 1
    assert payload["resultName"] == "merged.pdf"
    assert payload["operationOptions"] == ["merge_pdf"]
    assert payload["operationGroups"] == ["其他"]  # 无分类时归入"其他"
    assert "缺少运行时" in payload["ocrText"]

    rows = payload["matrixRows"]
    assert [row[0] for row in rows] == ["格式转换", "文档操作", "OCR"]
    assert rows[0][5] == "可用"
    assert rows[1][1] == "—"
    assert rows[2][5] == "缺少运行时"
    assert payload["pollDelays"] == [800, 1600, 3200, 6400, 8000, 8000]
    assert payload["maxPollFailures"] == 8
    assert payload["pollFailures"] == 0
    md = payload["understandingMarkdown"]
    assert md.startswith("# sample.pdf")
    assert "## Sample Title" in md
    assert "- **A**：B" in md
    assert payload["targetOptions"] == ["DOCX"]  # 选项只显示目标格式名
    info = payload["targetInfoParts"]
    assert info["source"] == "txt"
    assert info["target"] == "docx"
    assert info["quality"] == "高保真"
    assert info["state"] == "可用"
    assert info["desc"] == "文本 → Word"  # 说明移到下方
    assert payload["taskButtons"] == ["×", "取消"]
    assert any(
        button["text"] == "×" and not button["disabled"]
        for button in payload["terminalTaskButtons"]
    )
    assert payload["filterGroups"] == [["pending-task"], [], []]
    assert payload["taskCountText"] == "(2)"
    assert payload["selectedAfterAll"] == ["done-task"]  # 非终态任务不可选
    assert payload["batchVisible"] is True
    assert payload["batchCountText"] == "已选 1 项"
    assert payload["batchDownloadEnabled"] is True
    assert payload["page1Count"] == 5  # 每页 5 条
    assert payload["page2Count"] == 3  # 8 条任务，第 2 页剩 3 条
    assert payload["pagerVisible"] is True
    assert payload["pagerText"].startswith("第 1 / 2 页")
    assert payload["understandingInitial"] is None
    assert payload["exportDisabled"] is True


def test_frontend_no_longer_fetches_legacy_capability_endpoints():
    content = (ROOT / "web" / "app.js").read_text(encoding="utf-8")

    assert "apiFetch('/api/transformations')" in content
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


def test_capability_guide_is_shared_and_follows_reference_structure():
    guide = (ROOT / "web" / "capability-guide.js").read_text(encoding="utf-8")
    assert "window.CAPABILITY_GUIDE_HTML" in guide
    for heading in (
        "一、高精度 + 免费",
        "二、图片格式互转",
        "三、免费，但精度取决于源文件质量",
        "四、高精度有困难的",
        "五、扩展：非文档类",
        "六、三条判断规则",
        "七、避坑提示",
    ):
        assert heading in guide

    for filename, container in (
        ("index.html", "capability-guide"),
        ("desktop.html", "caps-guide"),
    ):
        html = (ROOT / "web" / filename).read_text(encoding="utf-8")
        assert f'id="{container}"' in html
        assert "/static/capability-guide.js?v=1" in html


def test_transformation_endpoint_carries_operation_result_name(tmp_path):
    container = Container(settings_for(tmp_path))
    try:
        items = list_transformations(container)
    finally:
        container.close()

    assert {item.kind for item in items} == {"conversion", "operation", "ocr", "understanding"}
    operations = [item for item in items if item.kind == "operation"]
    assert operations
    assert all(item.result_name for item in operations)
    managed = next(item for item in operations if item.identifier == "manage_pages")
    assert managed.result_name == "managed.pdf"
    assert all(item.result_name is None for item in items if item.kind == "conversion")
