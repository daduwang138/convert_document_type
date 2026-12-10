"""Office→PDF 的非阻断提示：能力层、快照层与前端契约。"""

from __future__ import annotations

from pathlib import Path

from convert_tool.application.dto import CapabilitySnapshot
from convert_tool.application.use_cases.ocr import OcrStatusSnapshot
from convert_tool.application.use_cases.transformation_sources import compose_transformations
from convert_tool.domain.value_objects import ConversionKey, FileFormat, Quality
from convert_tool.infrastructure.converters.factory import build_converter_registry

ROOT = Path(__file__).resolve().parent.parent


def test_office_pdf_capabilities_expose_hint():
    registry = build_converter_registry(libreoffice_path=None)
    for source in ("docx", "pptx", "xlsx"):
        capability = registry.find(ConversionKey(FileFormat(source), FileFormat("pdf")))
        assert capability is not None
        assert "WPS" in capability.hint


def test_non_office_conversions_have_no_hint():
    registry = build_converter_registry(libreoffice_path=None)
    for source, target in (("html", "pdf"), ("jpg", "png"), ("pdf", "txt")):
        capability = registry.find(ConversionKey(FileFormat(source), FileFormat(target)))
        assert capability is not None
        assert capability.hint == ""


def test_capability_snapshot_carries_hint():
    registry = build_converter_registry(libreoffice_path=None)
    capability = registry.find(ConversionKey(FileFormat("docx"), FileFormat("pdf")))
    snapshot = CapabilitySnapshot.from_capability(capability)
    assert snapshot.hint == capability.hint


def test_compose_transformations_passes_hint():
    conversion = CapabilitySnapshot(
        source="docx",
        target="pdf",
        label="Word → PDF",
        quality=Quality.BEST_EFFORT.value,
        available=True,
        reason="",
        hint="建议用 WPS 导出",
    )
    items = compose_transformations(
        [conversion], [], OcrStatusSnapshot(engine="none", available=False, reason=""), []
    )
    conversion_item = next(item for item in items if item.kind == "conversion")
    assert conversion_item.hint == "建议用 WPS 导出"
    operation_items = [item for item in items if item.kind != "conversion"]
    assert all(item.hint == "" for item in operation_items)


def test_frontends_render_hint():
    app_js = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
    desktop_js = (ROOT / "web" / "desktop.js").read_text(encoding="utf-8")
    index_html = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    desktop_html = (ROOT / "web" / "desktop.html").read_text(encoding="utf-8")
    assert "item.hint" in app_js and "ti-hint" in index_html
    assert "item.hint" in desktop_js and "target-hint" in desktop_html
