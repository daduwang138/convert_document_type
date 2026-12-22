"""MFQ 测试设计用例：全工程平台契约与设计可追溯性。

设计节点见 ``docs/TEST_DESIGN.md`` §1.1 / §2.6 / §3 / §4：
- MD-19 格式别名与全量转换键的输入守卫
- MD-20 202 项能力目录完整性
- MD-21 24 项文档操作准入矩阵
- FI-10 HTTP 目录与转换/操作注册表同源一致
- QC-08 测试设计引用真实可执行且节点有追踪
- QC-09 设计文档覆盖当前全部能力
"""

from __future__ import annotations

import fnmatch
import re
from collections import Counter
from pathlib import Path

import pytest

from convert_tool.application.use_cases.operations import ensure_operation_accepts
from convert_tool.domain.exceptions import (
    ConversionError,
    InvalidOperationInputError,
    UnsupportedConversionError,
    UnsupportedOperationError,
)
from convert_tool.domain.value_objects import (
    ConversionKey,
    FileFormat,
    OperationType,
    Quality,
)
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.factory import build_converter_registry
from convert_tool.infrastructure.operations.factory import build_operation_registry
from convert_tool.interfaces.http.container import Container
from convert_tool.interfaces.http.routers import list_transformations
from tests.conftest import ROOT, settings_for

_FORMAT_ALIASES = {
    "jpeg": "jpg",
    "jpe": "jpg",
    "docm": "docx",
    "dotx": "docx",
    "xlsm": "xlsx",
    "xltx": "xlsx",
    "pptm": "pptx",
    "ppsx": "pptx",
    "potx": "pptx",
    "jpeg2000": "jp2",
    "j2k": "jp2",
    "heif": "heic",
    "tif": "tiff",
    "htm": "html",
    "text": "txt",
    "markdown": "md",
    "yml": "yaml",
    "tex": "latex",
    "ltx": "latex",
}


def test_md19_format_aliases_and_all_conversion_keys_guard_missing_source(tmp_path):
    """MD-19：别名归一；每个已注册转换键都必须先过源文件守卫，不可用键给出原因。"""
    for raw, canonical in _FORMAT_ALIASES.items():
        assert FileFormat(raw).value == canonical
        assert FileFormat.from_filename(f"sample.{raw}").value == canonical
    assert FileFormat("dng").value == "raw"
    assert FileFormat("CR2").value == "raw"

    registry = build_converter_registry()
    missing = tmp_path / "missing-source.pdf"
    target = tmp_path / "target.bin"
    available = 0
    for capability in registry.capabilities():
        if not capability.available:
            assert capability.reason.strip(), f"{capability.key} 不可用但没有说明原因"
            with pytest.raises(UnsupportedConversionError):
                registry.resolve(capability.key)
            continue
        converter = registry.resolve(capability.key)
        with pytest.raises(ConversionError, match="源文件不存在"):
            converter.convert(ConversionContext(capability.key, missing, target))
        available += 1
    assert available > 0

    # OOXML 容器损坏时也必须在进入转换器前转成中文业务错误，不能冒原始 BadZipFile。
    for source_format in ("docx", "xlsx", "pptx"):
        key = ConversionKey(FileFormat(source_format), FileFormat("pdf"))
        capability = registry.find(key)
        if capability is None or not capability.available:
            continue
        broken = tmp_path / f"broken.{source_format}"
        broken.write_bytes(b"not a zip container")
        with pytest.raises(ConversionError, match="无法读取"):
            registry.resolve(key).convert(ConversionContext(key, broken, target))


def test_md20_capability_catalog_is_complete_and_well_formed(tmp_path):
    """MD-20：能力目录 202 项齐全、标识唯一、字段自洽，与两侧注册表同源。"""
    container = Container(settings_for(tmp_path))
    try:
        items = container.list_transformations.execute()
    finally:
        container.close()

    counts = Counter(item.kind for item in items)
    assert counts == {"conversion": 177, "operation": 24, "ocr": 1}
    assert len({item.identifier for item in items}) == len(items) == 202

    registry = build_converter_registry()
    conversion_items = [item for item in items if item.kind == "conversion"]
    conversion_ids = {f"{cap.key.source}->{cap.key.target}" for cap in registry.capabilities()}
    assert {item.identifier for item in conversion_items} == conversion_ids
    assert len({(item.source, item.target) for item in conversion_items}) == 177
    for item in conversion_items:
        assert item.label.strip()
        assert item.source and item.target and item.source != item.target
        assert item.quality in {quality.value for quality in Quality}
        assert isinstance(item.available, bool)
        if not item.available:
            assert item.reason.strip()

    operation_items = [item for item in items if item.kind == "operation"]
    assert {item.identifier for item in operation_items} == {op.value for op in OperationType}
    for item in operation_items:
        assert item.label.strip()
        assert item.result_name and "." in item.result_name
        assert item.category and item.category != "其他"
        assert item.min_files >= 1
        assert item.max_files is None or item.max_files >= item.min_files
        assert isinstance(item.available, bool)
        if not item.available:
            assert item.reason.strip()

    ocr_items = [item for item in items if item.kind == "ocr"]
    assert len(ocr_items) == 1
    assert ocr_items[0].identifier == "ocr"
    assert ocr_items[0].label.strip()
    assert ocr_items[0].available or ocr_items[0].reason.strip()


def test_md21_operation_admission_matrix_covers_every_operation():
    """MD-21：24 项操作的能力元数据、文件数上下限、格式白名单均完整生效。"""
    registry = build_operation_registry()
    capabilities = {cap.operation: cap for cap in registry.capabilities()}
    assert set(capabilities) == set(OperationType)
    assert len(capabilities) == 24

    for operation, capability in capabilities.items():
        assert capability.label.strip()
        assert capability.result_name and "." in capability.result_name
        assert capability.result_format.value
        assert capability.min_files >= 1
        assert capability.max_files is None or capability.max_files >= capability.min_files
        assert capability.accepted_formats
        assert capability.category and capability.category != "其他"
        if not capability.available:
            assert capability.reason.strip()
            with pytest.raises(UnsupportedOperationError):
                registry.run_paths(operation, [], Path("out.bin"))
            continue

        allowed = capability.accepted_formats[0]
        sample_count = max(1, capability.min_files)
        if capability.max_files is not None:
            sample_count = min(sample_count, capability.max_files)
        accepted = [f"sample{index}.{allowed}" for index in range(sample_count)]
        ensure_operation_accepts(capability, accepted)

        with pytest.raises(InvalidOperationInputError):
            ensure_operation_accepts(capability, [])

        wrong = next(
            fmt for fmt in ("xyz", "unsupportedfmt") if fmt not in capability.accepted_formats
        )
        wrong_files = [f"sample{index}.{wrong}" for index in range(sample_count)]
        with pytest.raises(InvalidOperationInputError, match="只接受"):
            ensure_operation_accepts(capability, wrong_files)

        if capability.max_files is not None:
            too_many = [f"sample{index}.{allowed}" for index in range(capability.max_files + 1)]
            with pytest.raises(InvalidOperationInputError):
                ensure_operation_accepts(capability, too_many)


def test_fi10_http_catalog_matches_operation_and_conversion_registries(tmp_path):
    """FI-10：HTTP 能力目录与转换注册表、操作注册表及列表用例保持同源。"""
    container = Container(settings_for(tmp_path))
    try:
        use_case_items = list(container.list_transformations.execute())
        http_items = list_transformations(container)
    finally:
        container.close()

    assert http_items == use_case_items
    http_conversions = {item.identifier for item in http_items if item.kind == "conversion"}
    http_operations = {item.identifier for item in http_items if item.kind == "operation"}
    registry_conversions = {
        f"{cap.key.source}->{cap.key.target}" for cap in build_converter_registry().capabilities()
    }
    registry_operations = {cap.operation.value for cap in build_operation_registry().capabilities()}
    assert http_conversions == registry_conversions
    assert http_operations == registry_operations


def _test_names(path: Path) -> set[str]:
    return set(re.findall(r"^def (test_\w+)", path.read_text(encoding="utf-8"), re.MULTILINE))


def _node_tokens(first_cell: str) -> set[str]:
    text = first_cell.strip()
    match = re.match(r"(MD|FI|QC)-(.+)$", text)
    if not match:
        return set()
    prefix = match.group(1)
    nodes: set[str] = set()
    for part in match.group(2).split("/"):
        numbers = re.findall(r"\d+", part)
        if numbers:
            nodes.add(f"{prefix}-{int(numbers[0]):02d}")
    return nodes


def test_qc08_test_design_references_exist_and_every_node_is_traced():
    """QC-08：设计文档里引用的测试文件/用例必须真实存在，设计节点必须有覆盖记录。"""
    design = ROOT / "docs" / "TEST_DESIGN.md"
    text = design.read_text(encoding="utf-8")

    missing: list[str] = []
    for token in re.findall(r"`([^`]+)`", text):
        if "tests/" not in token:
            continue
        for part in re.split(r"[；、]", token):
            part = part.strip().strip("`")
            if "::" in part:
                file_part, fn_pattern = part.split("::", 1)
            else:
                file_part, fn_pattern = part, ""
            file_part = file_part.strip()
            if not file_part.startswith("tests/") or not file_part.endswith(".py"):
                continue
            if "*" in file_part:
                if not list(ROOT.glob(file_part)):
                    missing.append(part)
                continue
            path = ROOT / file_part
            if not path.exists():
                missing.append(part)
                continue
            pattern = fn_pattern.strip()
            if not pattern:
                continue
            names = _test_names(path)
            if "*" in pattern:
                if not any(fnmatch.fnmatch(name, pattern) for name in names):
                    missing.append(part)
            elif pattern not in names:
                missing.append(part)
    assert not missing, f"TEST_DESIGN.md 引用了不存在的测试：{missing}"

    body, coverage_part = text.split("## 6. 覆盖追踪表", 1)
    coverage_part = coverage_part.split("## 7.", 1)[0]
    design_nodes = {
        f"{prefix}-{int(number):02d}" for prefix, number in re.findall(r"(MD|FI|QC)-(\d+)", body)
    }
    covered_nodes: set[str] = set()
    for line in coverage_part.splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if cells and re.match(r"(MD|FI|QC)-", cells[0]):
            covered_nodes |= _node_tokens(cells[0])
    assert design_nodes <= covered_nodes, (
        f"设计节点缺少覆盖追踪：{sorted(design_nodes - covered_nodes)}"
    )


def test_qc09_test_design_lists_every_live_capability():
    """QC-09：设计文档附录必须列出当前注册表中的每一项转换、文档操作与 OCR。"""
    text = (ROOT / "docs" / "TEST_DESIGN.md").read_text(encoding="utf-8")
    appendix = text.split("## 附录 A 全量能力清单", 1)
    assert len(appendix) == 2, "TEST_DESIGN.md 缺少附录 A 全量能力清单"
    capability_text = appendix[1]

    missing: list[str] = []
    for cap in build_converter_registry().capabilities():
        identifier = f"{cap.key.source}->{cap.key.target}"
        if f"`{identifier}`" not in capability_text:
            missing.append(identifier)
    for operation in OperationType:
        if f"`{operation.value}`" not in capability_text:
            missing.append(operation.value)
    if "`ocr`" not in capability_text:
        missing.append("ocr")
    assert not missing, f"附录 A 缺少能力：{missing[:20]}"
