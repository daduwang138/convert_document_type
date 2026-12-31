"""页数一致性守护测试：先保页数，再保可编辑精度，解析不了保留原格式。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _make_pdf(path: Path, pages: int = 2) -> None:
    import pymupdf

    document = pymupdf.open()
    for index in range(pages):
        page = document.new_page(width=400, height=500)
        page.insert_text((40, 80), f"Page {index + 1} heading", fontsize=18)
        page.insert_text((40, 120), "Body text line for page count guard", fontsize=11)
    document.save(str(path))
    document.close()


def _text(document) -> str:
    from docx.oxml.ns import qn

    return "\n".join(node.text or "" for node in document.element.body.iter(qn("w:t")))


def test_page_image_docx_keeps_pages_and_full_page_picture(tmp_path):
    from docx import Document
    from docx.oxml.ns import qn

    from convert_tool.infrastructure.converters.pdf_fixed_layout import build_page_image_docx

    pdf = tmp_path / "two.pdf"
    _make_pdf(pdf, pages=2)
    target = tmp_path / "raster.docx"
    build_page_image_docx(pdf, target)

    document = Document(str(target))
    assert len(document.sections) == 2
    assert abs(document.sections[0].page_width.pt - 400) < 1
    assert abs(document.sections[0].page_height.pt - 500) < 1
    anchors = list(document.element.body.iter(qn("wp:anchor")))
    assert len(anchors) >= 2, "每页应有一张整页锚定图片"
    assert not list(document.element.body.iter(qn("w:txbxContent")))
    # 整页图尺寸应贴近页面尺寸（400x500 pt -> EMU）
    extent = anchors[0].find(".//" + qn("wp:extent"))
    assert abs(int(extent.get("cx")) / 12700 - 400) < 2
    assert abs(int(extent.get("cy")) / 12700 - 500) < 2


def test_rendered_page_count_prefers_fast_com_statistics(tmp_path, monkeypatch):
    from convert_tool.infrastructure.converters import page_guard

    class FakeCom:
        def supports(self, fmt):
            return fmt.value == "docx"

        def count_docx_pages(self, _path):
            return 7

    class FakeOffice:
        com = FakeCom()

        def supports(self, fmt):
            raise AssertionError("COM 快速统计成功时不应退回渲染")

        def convert_to(self, *_args, **_kwargs):
            raise AssertionError("COM 快速统计成功时不应导出 PDF")

    monkeypatch.setattr(page_guard, "_office_engine", lambda: FakeOffice())
    docx = tmp_path / "x.docx"
    docx.write_bytes(b"x")
    assert page_guard.rendered_docx_page_count(docx) == 7


def test_enforce_page_count_keeps_matching_output(tmp_path):
    from convert_tool.infrastructure.converters.page_guard import enforce_page_count

    pdf = tmp_path / "two.pdf"
    _make_pdf(pdf, pages=2)
    target = tmp_path / "flow.docx"
    target.write_bytes(b"flow-sentinel")
    status = enforce_page_count(pdf, target, 2, counter=lambda _: 2)
    assert status == "matched"
    assert target.read_bytes() == b"flow-sentinel"


def test_enforce_page_count_can_preserve_editable_output_on_mismatch(tmp_path):
    from convert_tool.infrastructure.converters.page_guard import enforce_page_count

    pdf = tmp_path / "two.pdf"
    _make_pdf(pdf, pages=2)
    target = tmp_path / "ocr.docx"
    target.write_bytes(b"editable-ocr-sentinel")
    status = enforce_page_count(pdf, target, 2, counter=lambda _: 5, allow_degrade=False)
    assert status == "kept"
    assert target.read_bytes() == b"editable-ocr-sentinel"


def test_enforce_page_count_skips_when_renderer_unavailable(tmp_path):
    from convert_tool.infrastructure.converters.page_guard import enforce_page_count

    pdf = tmp_path / "two.pdf"
    _make_pdf(pdf, pages=2)
    target = tmp_path / "flow.docx"
    target.write_bytes(b"flow-sentinel")
    status = enforce_page_count(pdf, target, 2, counter=lambda _: None)
    assert status == "unverified"
    assert target.read_bytes() == b"flow-sentinel"


def test_enforce_page_count_falls_back_to_mixed_then_raster(tmp_path, monkeypatch):
    from docx import Document
    from docx.oxml.ns import qn

    from convert_tool.infrastructure.converters.docx_structure import inspect_docx
    from convert_tool.infrastructure.converters.page_guard import enforce_page_count

    pdf = tmp_path / "two.pdf"
    _make_pdf(pdf, pages=2)
    target = tmp_path / "flow.docx"
    target.write_bytes(b"flow-sentinel")

    # 流式 3 页不一致；自动回退新建可重排稿（页数 2）并保留可编辑文本。
    calls = {"n": 0}

    def counter(_path: Path) -> int:
        calls["n"] += 1
        return 3 if calls["n"] == 1 else 2

    status = enforce_page_count(pdf, target, 2, counter=counter)
    assert status == "fixed"
    document = Document(str(target))
    assert "Page 2 heading" in _text(document)
    assert not list(document.element.body.iter(qn("w:txbxContent")))
    assert inspect_docx(target)["kind"] in {"reflow", "mixed"}

    # 自动可重排也失败且固定版式仍不一致 -> 整页原图兜底
    from convert_tool.infrastructure.converters import page_guard

    monkeypatch.setattr(page_guard, "_try_mixed_fallback", lambda *_a, **_k: False)
    target2 = tmp_path / "flow2.docx"
    target2.write_bytes(b"flow-sentinel")
    sequence = iter([3, 4])
    status2 = enforce_page_count(pdf, target2, 2, counter=lambda _: next(sequence))
    assert status2 == "raster"
    raster = Document(str(target2))
    assert len(raster.sections) == 2
    assert not _text(raster).strip()
    assert list(raster.element.body.iter(qn("wp:anchor")))


def test_try_mixed_fallback_skips_oversize_pdf(tmp_path):
    from convert_tool.infrastructure.converters.page_guard import _try_mixed_fallback

    called = {"counter": 0}

    def counter(_path: Path) -> int:
        called["counter"] += 1
        return 1

    assert (
        _try_mixed_fallback(
            tmp_path / "big.pdf",
            tmp_path / "out.docx",
            201,
            counter,
            reason="超页数",
        )
        is False
    )
    assert called["counter"] == 0


def test_enforce_page_count_fixed_already_mismatch_goes_raster(tmp_path):
    from docx import Document
    from docx.oxml.ns import qn

    from convert_tool.infrastructure.converters.page_guard import enforce_page_count

    pdf = tmp_path / "two.pdf"
    _make_pdf(pdf, pages=2)
    target = tmp_path / "fixed.docx"
    target.write_bytes(b"fixed-sentinel")
    status = enforce_page_count(pdf, target, 2, counter=lambda _: 5, fixed_already=True)
    assert status == "raster"
    document = Document(str(target))
    assert len(document.sections) == 2
    assert list(document.element.body.iter(qn("wp:anchor")))
    assert not list(document.element.body.iter(qn("w:txbxContent")))


def test_fixed_layout_vertical_text_keeps_searchable_text(tmp_path):
    import pymupdf
    from docx import Document

    from convert_tool.infrastructure.converters.pdf_fixed_layout import build_fixed_layout

    pdf = tmp_path / "vertical.pdf"
    document = pymupdf.open()
    page = document.new_page(width=300, height=500)
    page.insert_text((40, 120), "VerticalLabel", fontsize=10, rotate=90)
    document.save(str(pdf))
    document.close()
    target = tmp_path / "fixed.docx"
    build_fixed_layout(pdf, target)
    doc = Document(str(target))
    assert "VerticalLabel" in _text(doc)


def test_converter_flow_page_mismatch_auto_falls_back_to_mixed(tmp_path):
    from docx import Document
    from docx.oxml.ns import qn

    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.docx_structure import inspect_docx
    from convert_tool.infrastructure.converters.pdf import PdfToDocxConverter

    pdf = tmp_path / "two.pdf"
    _make_pdf(pdf, pages=2)
    target = tmp_path / "out.docx"
    # 初稿 3 页；保真链修复后仍是 3 页；自动可重排回退临时文件 2 页
    sequence = iter([3, 3, 2])

    converter = PdfToDocxConverter(
        scanned_fallback=None, max_pages=50, docx_page_counter=lambda _: next(sequence)
    )
    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    converter.convert(ConversionContext(key=key, source_path=pdf, target_path=target))

    document = Document(str(target))
    assert "Page 2 heading" in _text(document)
    assert not list(document.element.body.iter(qn("w:txbxContent")))
    assert inspect_docx(target)["kind"] in {"reflow", "mixed"}


def test_converter_fixed_layout_page_mismatch_uses_raster(tmp_path, monkeypatch):
    from docx import Document
    from docx.oxml.ns import qn

    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.pdf import PdfToDocxConverter

    pdf = tmp_path / "two.pdf"
    _make_pdf(pdf, pages=2)
    target = tmp_path / "out.docx"
    monkeypatch.setenv("CONVERT_PDF_FIXED_LAYOUT", "1")
    converter = PdfToDocxConverter(
        scanned_fallback=None, max_pages=50, docx_page_counter=lambda _: 4
    )
    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    converter.convert(ConversionContext(key=key, source_path=pdf, target_path=target))

    document = Document(str(target))
    assert len(document.sections) == 2
    assert list(document.element.body.iter(qn("wp:anchor")))
    assert not list(document.element.body.iter(qn("w:txbxContent")))


def test_enforce_page_count_counts_fixed_once_without_formula_changes(tmp_path, monkeypatch):
    """固定版式无 OMML 改动时只核验一次页数，避免重复启动 WPS/Office。"""
    from convert_tool.infrastructure.converters import docx_layout_fidelity, page_guard

    monkeypatch.setattr(docx_layout_fidelity, "restore_formulas_fixed_layout", lambda *a, **k: 0)
    pdf = tmp_path / "two.pdf"
    _make_pdf(pdf, pages=2)
    target = tmp_path / "flow.docx"
    target.write_bytes(b"flow")
    calls = {"n": 0}

    def counter(_path: Path) -> int:
        calls["n"] += 1
        return 3 if calls["n"] == 1 else 2

    status = page_guard.enforce_page_count(pdf, target, 2, counter=counter)
    assert status == "fixed"
    assert calls["n"] == 2


def test_enforce_page_count_rechecks_after_omml_changes_pages(tmp_path, monkeypatch):
    """OMML 改动导致页数变化时重建无 OMML 固定版式并复核页数。"""
    from convert_tool.infrastructure.converters import docx_layout_fidelity, page_guard

    monkeypatch.setattr(docx_layout_fidelity, "restore_formulas_fixed_layout", lambda *a, **k: 1)
    pdf = tmp_path / "two.pdf"
    _make_pdf(pdf, pages=2)
    target = tmp_path / "flow.docx"
    target.write_bytes(b"flow")
    sequence = iter([3, 4, 2])

    def counter(_path: Path) -> int:
        return next(sequence)

    status = page_guard.enforce_page_count(pdf, target, 2, counter=counter)
    assert status == "fixed"


def test_dense_figure_long_document_prefers_fixed_layout(tmp_path):
    """图册/矢量密集长文档自动模式直接走固定版式，显式流式仍尊重用户。"""
    from convert_tool.domain.value_objects import ConversionKey, FileFormat, LayoutMode
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.fidelity.decision import Route, decide
    from convert_tool.infrastructure.converters.fidelity.ir import DocumentIR, PageIR, PageKind
    from convert_tool.infrastructure.converters.pdf import PdfToDocxConverter

    source = tmp_path / "dense.pdf"
    with source.open("wb") as stream:
        stream.truncate(21 * 1024 * 1024)
    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    context = ConversionContext(key, source, tmp_path / "out.docx")

    def _ir(image_count: int) -> DocumentIR:
        page = PageIR(
            index=0,
            width=595.0,
            height=842.0,
            kind=PageKind.BODY,
            form_score=0.0,
            line_count=40,
            rule_count=0,
            image_count=image_count,
            table_area_ratio=0.0,
            column_count=1,
            reasons=(),
        )
        return DocumentIR(source=source, pages=tuple(page for _ in range(12)))

    ir = _ir(1)
    converter = PdfToDocxConverter()
    auto = converter._collect_facts(context, 54, False)
    assert decide(auto, ir).route is Route.FIXED_GUARD
    assert decide(converter._collect_facts(context, 19, False), ir).route is Route.PDF2DOCX
    assert decide(auto, _ir(0)).route is Route.PDF2DOCX
    flow_context = ConversionContext(key, source, tmp_path / "flow.docx", layout=LayoutMode.FLOW)
    flow_facts = converter._collect_facts(flow_context, 54, False)
    assert flow_facts.auto_mode is False
    assert decide(flow_facts, ir).route is Route.PDF2DOCX


def test_extreme_long_document_prefers_fixed_layout(tmp_path):
    """800 页以上默认直接固定落版；普通长文档和显式流式不拦截。"""
    from convert_tool.domain.value_objects import ConversionKey, FileFormat, LayoutMode
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.fidelity.decision import (
        DEFAULT_THRESHOLDS,
        Route,
        decide,
    )
    from convert_tool.infrastructure.converters.pdf import PdfToDocxConverter

    source = tmp_path / "long.pdf"
    source.write_bytes(b"%PDF-1.4")
    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    converter = PdfToDocxConverter()
    limit = DEFAULT_THRESHOLDS.extreme_long_pages

    auto_context = ConversionContext(key, source, tmp_path / "auto.docx")
    assert decide(converter._collect_facts(auto_context, limit, False)).route is Route.FIXED_GUARD
    assert decide(converter._collect_facts(auto_context, limit - 1, False)).route is Route.PDF2DOCX

    flow_context = ConversionContext(key, source, tmp_path / "flow.docx", layout=LayoutMode.FLOW)
    assert decide(converter._collect_facts(flow_context, 911, False)).route is Route.PDF2DOCX

    fixed_context = ConversionContext(key, source, tmp_path / "fixed.docx", layout=LayoutMode.FIXED)
    assert decide(converter._collect_facts(fixed_context, 911, False)).route is Route.FIXED


def test_scanned_route_never_degrades_editable_ocr_to_raster(tmp_path, monkeypatch):
    """扫描件 OCR 页数超出时保留可编辑文本，不许用固定版式/整页图片覆盖。"""
    import pymupdf
    from docx import Document
    from docx.oxml.ns import qn

    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters import page_guard
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.pdf import PdfToDocxConverter

    pdf = tmp_path / "scan.pdf"
    document = pymupdf.open()
    document.new_page(width=400, height=500)
    document.save(str(pdf))
    document.close()

    class FakeScannedFallback:
        def convert(self, context: ConversionContext) -> None:
            output = Document()
            output.add_paragraph("OCR 可编辑文本")
            output.save(str(context.target_path))

    def forbid_degrade(*_args, **_kwargs):
        raise AssertionError("扫描件 OCR 路线不应降级为固定版式/整页原图")

    monkeypatch.setattr(page_guard, "_fallback_fixed", forbid_degrade)
    monkeypatch.setattr(page_guard, "_fallback_raster", forbid_degrade)

    target = tmp_path / "out.docx"
    converter = PdfToDocxConverter(
        scanned_fallback=FakeScannedFallback(),
        max_pages=50,
        docx_page_counter=lambda _: 2,
    )
    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    converter.convert(ConversionContext(key=key, source_path=pdf, target_path=target))

    result = Document(str(target))
    assert "OCR 可编辑文本" in _text(result)
    assert not list(result.element.body.iter(qn("wp:anchor")))
