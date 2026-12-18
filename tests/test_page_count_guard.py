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


def test_enforce_page_count_skips_when_renderer_unavailable(tmp_path):
    from convert_tool.infrastructure.converters.page_guard import enforce_page_count

    pdf = tmp_path / "two.pdf"
    _make_pdf(pdf, pages=2)
    target = tmp_path / "flow.docx"
    target.write_bytes(b"flow-sentinel")
    status = enforce_page_count(pdf, target, 2, counter=lambda _: None)
    assert status == "unverified"
    assert target.read_bytes() == b"flow-sentinel"


def test_enforce_page_count_falls_back_to_fixed_then_raster(tmp_path):
    from docx import Document
    from docx.oxml.ns import qn

    from convert_tool.infrastructure.converters.page_guard import enforce_page_count

    pdf = tmp_path / "two.pdf"
    _make_pdf(pdf, pages=2)
    target = tmp_path / "flow.docx"
    target.write_bytes(b"flow-sentinel")

    # 第 1 次：流式 3 页不一致；第 2 次：固定版式 2 页一致 -> 保留固定版式
    calls = {"n": 0}

    def fixed_ok(_path: Path) -> int:
        calls["n"] += 1
        return 3 if calls["n"] == 1 else 2

    status = enforce_page_count(pdf, target, 2, counter=fixed_ok)
    assert status == "fixed"
    document = Document(str(target))
    assert len(document.sections) == 2
    assert "Page 2 heading" in _text(document)
    assert list(document.element.body.iter(qn("w:txbxContent")))

    # 固定版式仍不一致 -> 整页原图兜底
    target2 = tmp_path / "flow2.docx"
    target2.write_bytes(b"flow-sentinel")
    sequence = iter([3, 4])
    status2 = enforce_page_count(pdf, target2, 2, counter=lambda _: next(sequence))
    assert status2 == "raster"
    raster = Document(str(target2))
    assert len(raster.sections) == 2
    assert not _text(raster).strip()
    assert list(raster.element.body.iter(qn("wp:anchor")))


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


def test_converter_flow_page_mismatch_auto_falls_back_to_fixed(tmp_path):
    from docx import Document
    from docx.oxml.ns import qn

    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.pdf import PdfToDocxConverter

    pdf = tmp_path / "two.pdf"
    _make_pdf(pdf, pages=2)
    target = tmp_path / "out.docx"
    calls = {"n": 0}

    def counter(_path: Path) -> int:
        calls["n"] += 1
        # 第一次是流式结果 -> 3 页；第二次是固定版式临时文件 -> 2 页
        return 3 if calls["n"] == 1 else 2

    converter = PdfToDocxConverter(scanned_fallback=None, max_pages=50, docx_page_counter=counter)
    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    converter.convert(ConversionContext(key=key, source_path=pdf, target_path=target))

    document = Document(str(target))
    assert len(document.sections) == 2
    assert "Page 2 heading" in _text(document)
    assert list(document.element.body.iter(qn("w:txbxContent")))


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
    from types import SimpleNamespace

    from convert_tool.domain.value_objects import ConversionKey, FileFormat, LayoutMode
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.pdf import PdfToDocxConverter

    source = tmp_path / "dense.pdf"
    with source.open("wb") as stream:
        stream.truncate(21 * 1024 * 1024)
    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    context = ConversionContext(key, source, tmp_path / "out.docx")
    ir = SimpleNamespace(pages=[SimpleNamespace(image_count=1)] * 12)
    converter = PdfToDocxConverter()
    assert converter._dense_figure_fixed_fallback(context, ir, 54)
    assert not converter._dense_figure_fixed_fallback(context, ir, 19)
    small_ir = SimpleNamespace(pages=[SimpleNamespace(image_count=0)] * 12)
    assert not converter._dense_figure_fixed_fallback(context, small_ir, 54)
    flow_context = ConversionContext(key, source, tmp_path / "flow.docx", layout=LayoutMode.FLOW)
    assert not converter._dense_figure_fixed_fallback(flow_context, ir, 54)


def test_checkpoint_kept_when_chain_output_matches(tmp_path: Path) -> None:
    from convert_tool.infrastructure.converters.page_guard import (
        verify_or_restore_checkpoint,
    )

    target = tmp_path / "out.docx"
    target.write_bytes(b"good-16")

    def counter(path: Path) -> int:
        return 16 if path.read_bytes() == b"good-16" else 24

    outcome, pages = verify_or_restore_checkpoint(target, 16, b"old", counter)
    assert outcome == "matched"
    assert pages == 16
    assert target.read_bytes() == b"good-16"


def test_checkpoint_rolls_back_when_flow_pass_inflates(tmp_path: Path) -> None:
    from convert_tool.infrastructure.converters.page_guard import (
        verify_or_restore_checkpoint,
    )

    target = tmp_path / "out.docx"
    target.write_bytes(b"flow-24")
    checkpoint = b"pre-flow-16"

    def counter(path: Path) -> int:
        data = path.read_bytes()
        if data == b"flow-24":
            return 24
        if data == checkpoint:
            return 16
        return 99

    outcome, pages = verify_or_restore_checkpoint(target, 16, checkpoint, counter)
    assert outcome == "rolled_back"
    assert pages == 16
    assert target.read_bytes() == checkpoint


def test_checkpoint_still_mismatch_goes_to_full_guard(tmp_path: Path) -> None:
    from convert_tool.infrastructure.converters.page_guard import (
        verify_or_restore_checkpoint,
    )

    target = tmp_path / "out.docx"
    target.write_bytes(b"flow-24")
    checkpoint = b"pre-flow-18"

    def counter(path: Path) -> int:
        return {b"flow-24": 24, b"pre-flow-18": 18}[path.read_bytes()]

    outcome, pages = verify_or_restore_checkpoint(target, 16, checkpoint, counter)
    assert outcome == "mismatch"
    assert pages == 18
    assert target.read_bytes() == checkpoint


def test_checkpoint_without_renderer_unverified(tmp_path: Path) -> None:
    from convert_tool.infrastructure.converters.page_guard import (
        verify_or_restore_checkpoint,
    )

    target = tmp_path / "out.docx"
    target.write_bytes(b"x")

    def counter(_path: Path) -> None:
        return None

    outcome, pages = verify_or_restore_checkpoint(target, 16, b"cp", counter)
    assert outcome == "unverified"
    assert pages is None
    assert target.read_bytes() == b"x"


def test_fidelity_chain_invokes_before_pass_hook(tmp_path: Path) -> None:
    from types import SimpleNamespace

    from convert_tool.infrastructure.converters.fidelity.chain import (
        FidelityChain,
        FidelityPass,
    )
    from convert_tool.infrastructure.converters.fidelity.engine import EngineKind
    from convert_tool.infrastructure.converters.fidelity.ir import PageKind

    seen: list[str] = []

    def apply(_ctx, _doc) -> int:
        return 1

    pass_ = FidelityPass(
        "flow_lines",
        frozenset({EngineKind.PDF2DOCX}),
        frozenset({PageKind.BODY}),
        apply,
    )
    chain = FidelityChain([pass_])
    context = SimpleNamespace(
        docx_path=tmp_path / "missing.docx",
        engine=EngineKind.PDF2DOCX,
        ir=SimpleNamespace(kinds=frozenset({PageKind.BODY})),
    )
    results = chain.run(context, before_pass=lambda name, _doc: seen.append(name))
    assert seen == ["flow_lines"]
    assert results[0].changed == 1
