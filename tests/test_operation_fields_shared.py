"""操作参数输入：网页版与桌面版共用同一份定义，且与后端表单契约一致。"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"
# 后端可选参数，故意不暴露到界面（高级用法）。
INTERNAL_PARAMS = {"min_pages"}


def _shared_fields() -> dict[str, set[str]]:
    text = (WEB / "operation-fields.js").read_text(encoding="utf-8")
    start = text.index("const OPERATION_FIELDS = {")
    body = text[start : text.index("\n};", start)]
    fields: dict[str, set[str]] = {}
    for block in re.split(r"\n  (?=[a-z_]+:)", body)[1:]:
        name = re.match(r"([a-z_]+):", block.strip()).group(1)
        fields[name] = set(re.findall(r"key: '(\w+)'", block))
    return fields


def _router_form_fields() -> set[str]:
    text = (ROOT / "convert_tool" / "interfaces" / "http" / "routers.py").read_text(
        encoding="utf-8"
    )
    start = text.index("def run_operation")
    body = text[start : text.index("\n@router", start)]
    return set(re.findall(r"(\w+): str \| None = Form\(None\)", body))


def test_shared_fields_match_backend_form_contract():
    exposed = set().union(*_shared_fields().values())

    assert exposed == _router_form_fields() - INTERNAL_PARAMS


def test_every_operation_with_input_is_covered():
    """有参数的操作都要能在界面上输入，不能只出现在后端。"""
    fields = _shared_fields()

    assert fields["pdf_compare"] == {"mode", "context_lines", "dpi"}
    assert fields["content_cleanup"] == {"mode", "text", "types"}
    assert fields["pdf_optimize"] == {"mode", "level", "threshold"}
    assert fields["crop_pdf"] == {"left", "right", "top", "bottom"}


def test_both_frontends_use_the_shared_definition():
    for name in ("app.js", "desktop.js"):
        source = (WEB / name).read_text(encoding="utf-8")
        assert "const OPERATION_FIELDS = {" not in source
        assert "const OP_FIELDS = {" not in source
        assert "OPERATION_FIELDS[" in source


def test_pages_load_shared_script_before_their_own():
    # index.html 由 HTTP 服务提供，走 /static/；desktop.html 走 file://，用相对路径。
    # 只约束「共享脚本先于页面脚本」，不约束路径前缀。
    for page, script in (("index.html", "app.js"), ("desktop.html", "desktop.js")):
        source = (WEB / page).read_text(encoding="utf-8")
        shared_at = source.index("operation-fields.js")
        own_at = source.index(script)
        assert shared_at < own_at, f"{page} 必须先加载 operation-fields.js"


def test_every_entry_is_renderable():
    """每条定义都要带 label/type/default，select 必须带 options。"""
    for line in (WEB / "operation-fields.js").read_text(encoding="utf-8").splitlines():
        if "key: '" not in line:
            continue
        assert "label:" in line and "type:" in line and "default:" in line, line
        if "type: 'select'" in line:
            assert "options: [[" in line, line


def test_transformations_expose_operation_category(tmp_path):
    """下拉分组依赖接口返回 category，缺了就会退化成单一「其他」组。"""
    from convert_tool.interfaces.http.container import Container
    from tests.conftest import settings_for

    container = Container(settings_for(tmp_path))
    try:
        items = [
            item for item in container.list_transformations.execute() if item.kind == "operation"
        ]
    finally:
        container.close()

    assert {item.category for item in items} == {
        "页面与版面",
        "压缩与归档",
        "安全与表单",
        "内容编辑",
        "比较与分析",
        "数据抽取",
    }


def test_both_frontends_group_by_category():
    web = (WEB / "app.js").read_text(encoding="utf-8")
    desktop = (WEB / "desktop.js").read_text(encoding="utf-8")

    assert "category: item.category" in web
    assert "optgroup" in web
    assert "optgroup" in desktop
