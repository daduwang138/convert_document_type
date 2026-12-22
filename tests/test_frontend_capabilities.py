from __future__ import annotations

from convert_tool.interfaces.http.container import Container
from convert_tool.interfaces.http.routers import list_transformations
from tests.conftest import ROOT, settings_for, web_app_source


def test_frontend_no_longer_fetches_legacy_capability_endpoints():
    content = web_app_source()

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
    app = web_app_source()

    assert "function taskViewModel" in core
    assert "taskViewModel," in core
    assert "coreTaskViewModel" in app
    # 文案 / 时间 / 备注不再在页面脚本里重复实现。
    assert "function taskTime" not in app


def test_frontend_waits_for_service_before_loading():
    app = web_app_source()
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")

    assert "async function waitForService()" in app
    assert "apiFetch('/api/health')" in app
    assert "async function bootstrap()" in app
    # 页面先于服务就绪是正常时序，不能再无条件单次请求后报「连不上」。
    assert "restoreTasks();\nloadCapabilities();" not in app
    assert "bootstrap();" in app
    # 直接双击 HTML 会走 file://，必须给出明确提示。
    assert "location.protocol === 'file:'" in app
    # 静态资源版本号必须随脚本更新递增。
    assert "app.js?v=56" in html
    assert "core.js?v=10" in html
    # app.js 已按视图拆分为多个经典脚本，必须按顺序在入口前全部加载。
    modules = (
        "app-core.js?v=2",
        "app-convert.js?v=1",
        "app-tasks.js?v=2",
        "app-operations.js?v=2",
        "app-capabilities.js?v=1",
    )
    positions = []
    for module in modules:
        assert module in html
        positions.append(html.index(module))
    positions.append(html.index("app.js?v=56"))
    assert positions == sorted(positions), "app-*.js 必须在 app.js 之前并按依赖顺序加载"


def test_theme_toggle_and_dark_variables_are_wired():
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    style = (ROOT / "web" / "style.css").read_text(encoding="utf-8")
    app = web_app_source()

    assert 'id="theme-toggle"' in html
    assert 'name="color-scheme" content="light dark"' in html
    assert "style.css?v=57" in html
    assert "localStorage.getItem('convert_theme')" in html
    assert ':root[data-theme="dark"]' in style
    assert "function initTheme()" in app
    assert "localStorage.setItem('convert_theme'" in app


def test_pdf_password_input_is_wired():
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    assert 'id="pdf-password"' in html
    assert 'type="password"' in html

    app = web_app_source()
    assert "form.append('password'" in app
    assert "pdf_password_required" in app


def test_image_export_controls_are_wired():
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    app = web_app_source()
    core = (ROOT / "web" / "core.js").read_text(encoding="utf-8")
    style = (ROOT / "web" / "style.css").read_text(encoding="utf-8")

    for field_id in (
        "image-export-field",
        "img-preset",
        "img-quality",
        "img-target-kb",
        "img-width",
        "img-height",
        "img-dpi",
        "img-rotate",
        "img-flip",
        "img-background",
        "img-bg-custom",
        "img-color-mode",
        "img-subsampling",
        "img-metadata",
        "img-bit-depth",
        "img-palette-colors",
        "img-dither",
        "img-tiff-compression",
        "img-frames",
        "img-ico-multi-size",
        "img-icc",
    ):
        assert f'id="{field_id}"' in html
    assert "function renderImageExportField" in app
    assert "function appendImageExportOptions" in app
    assert "form.append('image_preset'" in app
    assert "addOptional('chroma_subsampling'" in app
    for field in (
        "bit_depth",
        "palette_colors",
        "dither",
        "tiff_compression",
        "frames",
        "ico_multi_size",
        "icc",
    ):
        assert f"addOptional('{field}'" in app
    assert "IMAGE_EXPORT_SOURCES" in core
    assert "'avif', 'psd'" in core
    assert "'psd', 'raw'" in core
    assert "'heic', 'avif'" in core
    assert ".image-export-grid" in style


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

    assert {item.kind for item in items} == {"conversion", "operation", "ocr"}
    operations = [item for item in items if item.kind == "operation"]
    assert operations
    assert all(item.result_name for item in operations)
    managed = next(item for item in operations if item.identifier == "manage_pages")
    assert managed.result_name == "managed.pdf"
    assert all(item.result_name is None for item in items if item.kind == "conversion")


def test_removed_document_understanding_has_no_frontend_entry():
    html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    app = web_app_source()
    core = (ROOT / "web" / "core.js").read_text(encoding="utf-8")
    style = (ROOT / "web" / "style.css").read_text(encoding="utf-8")

    for text in (html, app, core, style):
        assert "文档解析" not in text
        assert "understanding" not in text
        assert "understand-" not in text
    assert 'data-tab="parse"' not in html
    assert "/api/understand" not in app
