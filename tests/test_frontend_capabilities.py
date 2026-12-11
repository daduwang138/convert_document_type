from __future__ import annotations

from convert_tool.interfaces.http.container import Container
from convert_tool.interfaces.http.routers import list_transformations
from tests.conftest import ROOT, settings_for


def test_frontend_no_longer_fetches_legacy_capability_endpoints():
    content = (ROOT / "web" / "app.js").read_text(encoding="utf-8")

    assert "apiFetch('/api/transformations')" in content
    assert "fetch('/api/capabilities')" not in content
    assert "fetch('/api/ocr/status')" not in content
    assert "state.operations = await response.json()" not in content
    assert "state.transformations.filter((item) => item.kind === kind)" in content
    assert "cap-search" in content
    assert "splitCapabilityView" in content
    assert "KIND_LABEL" in content


def test_task_row_view_model_is_shared():
    core = (ROOT / "web" / "core.js").read_text(encoding="utf-8")
    app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    desktop = (ROOT / "web" / "desktop.js").read_text(encoding="utf-8")

    assert "function taskViewModel" in core
    assert "taskViewModel," in core
    assert "coreTaskViewModel" in app
    assert "coreTaskViewModel" in desktop
    # 文案 / 时间 / 备注不再在两端各写一份。
    assert "function taskTime" not in app
    assert "function taskTime" not in desktop


def test_capability_view_is_chip_based():
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert 'id="cap-search"' in html
    assert 'id="matrix-body" class="cap-groups"' in html
    assert "<table" not in html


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
