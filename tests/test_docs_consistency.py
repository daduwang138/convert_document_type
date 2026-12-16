"""文档 / 打包说明与代码事实的一致性门禁。

这些断言让「文档漂移」在提交前就暴露，而不是等用户逐页比对才发现。
"""

from __future__ import annotations

import ast
import re
from collections import Counter
from pathlib import Path

from fastapi.routing import APIRoute

from build_server import INSTRUCTIONS
from convert_tool.config.settings import Settings
from convert_tool.interfaces.http import routers
from convert_tool.interfaces.http.container import Container

ROOT = Path(__file__).resolve().parents[1]
_ROUTE_ROW = re.compile(
    r"^\|\s*(GET|POST|PUT|DELETE|PATCH)\s*\|\s*`?(/api/[^`\s|]*)`?\s*\|",
    re.MULTILINE,
)


def _live_routes() -> set[tuple[str, str]]:
    routes: set[tuple[str, str]] = set()
    for route in routers.router.routes:
        if not isinstance(route, APIRoute):
            continue
        for method in route.methods:
            if method not in {"HEAD", "OPTIONS"}:
                path = route.path if route.path.startswith("/api/") else f"/api{route.path}"
                routes.add((method, path))
    return routes


def _runtime_env_names() -> set[str]:
    """从运行时代码 AST 中收集 CONVERT_* / LIBREOFFICE_PATH 环境变量读取。"""
    names: set[str] = set()
    files = [*Path(ROOT / "convert_tool").rglob("*.py"), ROOT / "main.py", ROOT / "build_server.py"]
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            first = node.args[0]
            if not isinstance(first, ast.Constant) or not isinstance(first.value, str):
                continue
            func = node.func
            if isinstance(func, ast.Name) and func.id == "_external_endpoint_fields":
                for suffix in ("ENDPOINT", "API_KEY", "TIMEOUT", "ALLOW_PRIVATE"):
                    names.add(f"{first.value}_{suffix}")
                continue
            if first.value.startswith("CONVERT_") or first.value == "LIBREOFFICE_PATH":
                names.add(first.value)
                continue
    return names


def test_docs_and_packaging_match_live_capability_counts(tmp_path):
    settings = Settings(storage_dir=tmp_path / "storage", web_dir=ROOT / "web", open_browser=False)
    container = Container(settings)
    try:
        items = container.list_transformations.execute()
    finally:
        container.close()

    counts = Counter(item.kind for item in items)
    total = len(items)
    conversions = counts["conversion"]
    operations = counts["operation"]
    ocr = counts["ocr"]

    assert counts == {"conversion": 174, "operation": 23, "ocr": 1}
    assert total == 198

    inventory = (ROOT / "docs" / "CAPABILITY_INVENTORY.md").read_text(encoding="utf-8")
    assert f"| 格式转换 | **{conversions}** |" in inventory
    assert f"| 文档操作 | **{operations}** |" in inventory
    assert f"| **能力矩阵合计** | **{total}** |" in inventory
    quality = Counter(item.quality for item in items if item.kind == "conversion")
    assert quality == {"high": 120, "lossless": 37, "best_effort": 17}
    assert f"| `high` 高保真 | {quality['high']} |" in inventory
    assert f"| `lossless` 无损 | {quality['lossless']} |" in inventory
    assert f"| `best_effort` 尽力还原 | {quality['best_effort']} |" in inventory
    conversion_items = [item for item in items if item.kind == "conversion"]
    sources = {item.source for item in conversion_items}
    targets = {item.target for item in conversion_items}
    assert (len(sources), len(targets)) == (31, 24)
    assert "31 种源格式 → 24 种目标格式" in inventory

    matrix = (ROOT / "docs" / "CONVERSION_MATRIX.md").read_text(encoding="utf-8")
    assert (
        f"**{conversions} 条转换能力 · {operations} 项文档操作 · {ocr} 项 OCR**"
        f"（`GET /api/transformations` 实测 {total} 条）" in matrix
    )

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert f"格式转换（{conversions} 条）" in readme
    assert f"文档操作（{operations} 项" in readme
    assert "OCR 与版面分析" in readme

    assert (
        f"共 {total} 项能力（{conversions} 项格式转换 + {operations} 项文档操作 + {ocr} 项 OCR）"
        in INSTRUCTIONS
    )


def test_docs_api_tables_match_live_routes():
    live = _live_routes()
    assert len(live) == 15

    for relative in ("README.md", "docs/ARCHITECTURE.md"):
        text = (ROOT / relative).read_text(encoding="utf-8")
        documented = set(_ROUTE_ROW.findall(text))
        assert documented == live, (
            f"{relative} 端点表与 routers.py 不一致（多={documented - live}，少={live - documented}）"
        )


def test_design_env_reference_matches_runtime_env_reads():
    design = (ROOT / "docs" / "DESIGN.md").read_text(encoding="utf-8")
    section = design.split("## 完整环境变量参考", 1)[1].split("\n## ", 1)[0]
    documented = set(re.findall(r"\b(?:CONVERT_[A-Z0-9_]+|LIBREOFFICE_PATH)\b", section))
    runtime = _runtime_env_names()

    assert documented == runtime, (
        f"DESIGN 环境变量参考与代码不一致（文档多={sorted(documented - runtime)}，"
        f"代码多={sorted(runtime - documented)}）"
    )


def test_active_docs_do_not_reference_removed_understanding_feature():
    removed = ("文档解析", "/api/understand", "kind=understanding", 'kind="understanding"')
    for relative in (
        "README.md",
        "docs/ARCHITECTURE.md",
        "docs/DESIGN.md",
        "docs/CAPABILITY_INVENTORY.md",
        "docs/CONVERSION_MATRIX.md",
        "docs/TEST_DESIGN.md",
        "docs/INDUSTRY_LEADER_GAP.md",
        "docs/PROJECT_GOALS.md",
    ):
        text = (ROOT / relative).read_text(encoding="utf-8")
        for token in removed:
            assert token not in text, f"{relative} 仍引用已下线功能：{token}"


def test_packaging_instructions_cover_optional_dependencies_and_scope():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    assert ".[raw]" in readme
    for token in ("JXL", "CMYK", "HDR"):
        assert token in readme, f"README 未说明 {token} 的打包/实施口径"

    for token in ("rawpy", "JPEG XL", "CMYK", "HDR"):
        assert token in INSTRUCTIONS, f"打包内置使用说明未同步：{token}"

    for text, name in ((readme, "README"), (INSTRUCTIONS, "使用说明")):
        for token in ("WPS", "Microsoft Office", "LibreOffice"):
            assert token in text, f"{name} 未说明 Office 依赖：{token}"
        assert "安装" in text


def test_installer_distribution_is_completely_removed():
    assert not (ROOT / "build_installer.ps1").exists()
    assert not (ROOT / "installer").exists()

    workflow = (ROOT / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    for token in ("build_installer", "Inno Setup", "installer/", "setup.exe"):
        assert token not in workflow, f"release.yml 仍包含安装版流程：{token}"
    assert "绿色免安装" in workflow
    assert "convert-tool-*.zip" in workflow

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for token in ("build_installer", "Inno Setup", "setup.exe", "安装包"):
        assert token not in readme, f"README 仍包含安装版说明：{token}"
    assert "只保留绿色免安装版" in readme

    assert "安装包" not in INSTRUCTIONS
    assert "绿色免安装版" in INSTRUCTIONS
