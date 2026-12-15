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


def test_frontend_uses_the_shared_definition():
    source = (WEB / "app.js").read_text(encoding="utf-8")
    assert "const OPERATION_FIELDS = {" not in source
    assert "const OP_FIELDS = {" not in source
    assert "OPERATION_FIELDS[" in source


def test_page_loads_shared_script_before_its_own():
    source = (WEB / "index.html").read_text(encoding="utf-8")
    shared_at = source.index("operation-fields.js")
    own_at = source.index("app.js")
    assert shared_at < own_at, "index.html 必须先加载 operation-fields.js"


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
        "图片处理",
        "压缩与归档",
        "安全与表单",
        "内容编辑",
        "比较与分析",
        "数据抽取",
    }


def test_frontend_groups_by_category():
    web = (WEB / "app.js").read_text(encoding="utf-8")

    assert "category: item.category" in web
    assert "optgroup" in web


def _blocks() -> dict[str, str]:
    text = (WEB / "operation-fields.js").read_text(encoding="utf-8")
    start = text.index("const OPERATION_FIELDS = {")
    body = text[start : text.index("\n};", start)]
    blocks: dict[str, str] = {}
    for block in re.split(r"\n  (?=[a-z_]+:)", body)[1:]:
        name = re.match(r"([a-z_]+):", block.strip()).group(1)
        blocks[name] = block
    return blocks


def test_conditional_fields_reference_real_select_values():
    """`showWhen` 只能挂在真实的分流下拉上，且取值必须来自该下拉的选项。

    块级编辑一次有 12 个参数，靠 `showWhen` 按 action 只显示相关的几个；
    写错 key 或 value 不会报错，只会让字段永远隐藏——所以在这里锁住。
    """
    for name, block in _blocks().items():
        for key, values in re.findall(r"showWhen: \{ key: '(\w+)', values: \[([^\]]*)\] \}", block):
            driver = re.search(
                rf"key: '{key}', label: '[^']*', type: 'select', options: \[(.*?)\], default:",
                block,
            )
            assert driver, f"{name}: showWhen 指向的 {key} 不是 select"
            options = set(re.findall(r"\['([\w-]+)'", driver.group(1)))
            wanted = set(re.findall(r"'([\w-]+)'", values))
            assert wanted <= options, f"{name}: showWhen 取值 {wanted - options} 不在 {key} 选项里"


def test_block_edit_fields_shrink_with_action():
    """改字只显示 4 个字段，批注不显示 replacements —— 避免十几个框堆在一起。"""
    block = _blocks()["pdf_edit_content"]

    def visible(action: str) -> set[str]:
        shown = set()
        for line in block.splitlines():
            match = re.search(r"key: '(\w+)'", line)
            if not match:
                continue
            condition = re.search(r"showWhen: \{ key: 'action', values: \[([^\]]*)\] \}", line)
            if not condition or f"'{action}'" in condition.group(1):
                shown.add(match.group(1))
        return shown

    assert visible("update_text") == {"action", "replacements", "fit", "page"}
    assert visible("delete_text") == {"action", "replacements", "page"}
    assert "replacements" not in visible("annotate")
    assert {"style", "content", "text", "rect"} <= visible("annotate")
    assert visible("insert_image") == {"action", "page", "rect", "x", "y", "width", "anchor"}
