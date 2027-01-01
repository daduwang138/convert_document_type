"""页数守护的判定时机与显式可编辑模式。

守护按转换器的实际调用顺序验证：用记录型保真链替换真实保真链，用计数器模拟
Office 的计页结果，断言每一步之后是保留可编辑结果，还是回退保留原版式。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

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


def _body_text(target: Path) -> str:
    from docx import Document
    from docx.oxml.ns import qn

    return "\n".join(node.text or "" for node in Document(str(target)).element.body.iter(qn("w:t")))


def _textbox_count(target: Path) -> int:
    from docx import Document
    from docx.oxml.ns import qn

    return len(list(Document(str(target)).element.body.iter(qn("w:txbxContent"))))


class _RecordingChain:
    """替换真实保真链：只记录每次运行覆盖的步骤范围，不改动 DOCX。"""

    runs: list[tuple[str, bool]] = []

    def __init__(self, *_args, **_kwargs) -> None:
        pass

    @classmethod
    def reset(cls) -> None:
        cls.runs = []

    def run(self, _context, *, include_deferred: bool = True) -> list:
        _RecordingChain.runs.append(("run", include_deferred))
        return []

    def run_deferred(self, _context) -> list:
        _RecordingChain.runs.append(("deferred", True))
        return []


@pytest.fixture
def recording_chain(monkeypatch):
    from convert_tool.infrastructure.converters import fidelity

    _RecordingChain.reset()
    monkeypatch.setattr(fidelity, "FidelityChain", _RecordingChain)
    return _RecordingChain


@pytest.fixture
def good_quality(monkeypatch):
    """最终版面质量门按通过处理，测试不依赖本机 Office 渲染。"""
    from convert_tool.infrastructure.converters import layout_quality

    monkeypatch.setattr(
        layout_quality,
        "assess_docx_layout",
        lambda *_args, **_kwargs: layout_quality.LayoutQuality(0.95, 0.90, 500, 2),
    )


def _convert(tmp_path: Path, counter, *, layout=None) -> Path:
    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.pdf import PdfToDocxConverter

    pdf = tmp_path / "two.pdf"
    _make_pdf(pdf, pages=2)
    target = tmp_path / "out.docx"
    converter = PdfToDocxConverter(scanned_fallback=None, max_pages=50, docx_page_counter=counter)
    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    converter.convert(
        ConversionContext(key=key, source_path=pdf, target_path=target, layout=layout)
    )
    return target


def test_explicit_flow_keeps_editable_output_when_pages_differ(tmp_path):
    """显式选择可编辑：页数不一致也不换成文本框，也不为核验页数启动 Office。"""
    from convert_tool.domain.value_objects import LayoutMode

    counter_calls: list[Path] = []

    def always_mismatch(path: Path) -> int:
        counter_calls.append(path)
        return 9

    target = _convert(tmp_path, always_mismatch, layout=LayoutMode.FLOW)

    assert counter_calls == []
    assert _textbox_count(target) == 0
    assert "Page 2 heading" in _body_text(target)


def test_auto_rechecks_pages_after_cheap_passes(tmp_path, recording_chain, good_quality):
    """初稿页数不一致时，先跑完除公式 OCR 外的修复再过质量门；达标就保留可编辑结果。"""
    # 初稿 3 页；修复后 2 页；公式识别后复核 2 页
    sequence = iter([3, 2, 2])

    target = _convert(tmp_path, lambda _path: next(sequence))

    assert _textbox_count(target) == 0
    assert "Page 2 heading" in _body_text(target)
    assert recording_chain.runs == [("run", False), ("deferred", True)]


def test_auto_still_mismatch_after_cheap_passes_skips_formula_ocr(
    tmp_path, recording_chain, good_quality
):
    """修复后页数仍不一致：回退保留原版式，公式 OCR 不运行。"""
    # 初稿 3 页；修复后仍 3 页；固定版式临时文件 2 页
    sequence = iter([3, 3, 2])

    target = _convert(tmp_path, lambda _path: next(sequence))

    from convert_tool.infrastructure.converters.docx_structure import inspect_docx

    assert inspect_docx(target)["kind"] in {"mixed", "reflow"}
    assert "Page 2 heading" in _body_text(target)
    assert recording_chain.runs == [("run", False)]


def test_auto_low_layout_quality_after_cheap_passes_skips_formula_ocr(
    tmp_path, recording_chain, monkeypatch
):
    """修复后页数一致但版面错位明显：按原规则回退保留原版式，公式 OCR 不运行。"""
    from convert_tool.infrastructure.converters import layout_quality

    monkeypatch.setattr(
        layout_quality,
        "assess_docx_layout",
        lambda *_args, **_kwargs: layout_quality.LayoutQuality(0.60, 0.20, 120, 2),
    )
    # 初稿 3 页；修复后 2 页；固定版式临时文件 2 页
    sequence = iter([3, 2, 2])

    target = _convert(tmp_path, lambda _path: next(sequence))

    from convert_tool.infrastructure.converters.docx_structure import inspect_docx

    assert inspect_docx(target)["kind"] in {"mixed", "reflow"}
    assert "Page 2 heading" in _body_text(target)
    assert recording_chain.runs == [("run", False)]


def test_auto_matching_draft_runs_full_chain_once(tmp_path, recording_chain, good_quality):
    """初稿页数一致：保真链按原顺序一次跑完，之后只做一次最终质量门。"""
    counter_calls: list[Path] = []

    def always_match(path: Path) -> int:
        counter_calls.append(path)
        return 2

    target = _convert(tmp_path, always_match)

    assert _textbox_count(target) == 0
    assert recording_chain.runs == [("run", True)]
    assert len(counter_calls) == 2


def test_auto_without_office_runs_full_chain_and_skips_gate(tmp_path, recording_chain):
    """本机没有 Office/WPS 时无法核验页数：保真链一次跑完，不做页数回退。"""
    counter_calls: list[Path] = []

    def unavailable(path: Path) -> None:
        counter_calls.append(path)
        return None

    target = _convert(tmp_path, unavailable)

    assert _textbox_count(target) == 0
    assert recording_chain.runs == [("run", True)]
    assert len(counter_calls) == 1


def _snapshot_leftovers(folder: Path) -> list[str]:
    return [path.name for path in folder.iterdir() if ".pre-ocr" in path.name]


def test_auto_restores_draft_before_formula_ocr_when_pagination_changes(
    tmp_path, recording_chain, good_quality
):
    """公式识别改变了分页：退回识别前已达标的可编辑稿，不换成文本框。"""
    # 初稿 3 页；修复后过质量门 2 页；公式识别后 4 页
    sequence = iter([3, 2, 4])

    target = _convert(tmp_path, lambda _path: next(sequence))

    assert _textbox_count(target) == 0
    assert "Page 2 heading" in _body_text(target)
    assert recording_chain.runs == [("run", False), ("deferred", True)]
    assert _snapshot_leftovers(tmp_path) == []


def test_auto_falls_back_when_no_draft_copy_could_be_kept(
    tmp_path, recording_chain, good_quality, monkeypatch
):
    """没能留下识别前的副本：公式识别改变分页后按原规则回退保留原版式。"""
    from convert_tool.infrastructure.converters import pdf

    monkeypatch.setattr(pdf, "_snapshot", lambda _target: None)
    # 初稿 3 页；修复后 2 页；识别后 4 页；固定版式临时文件 2 页
    sequence = iter([3, 2, 4, 2])

    target = _convert(tmp_path, lambda _path: next(sequence))

    from convert_tool.infrastructure.converters.docx_structure import inspect_docx

    assert inspect_docx(target)["kind"] in {"mixed", "reflow"}
    assert "Page 2 heading" in _body_text(target)
    assert recording_chain.runs == [("run", False), ("deferred", True)]
    assert _snapshot_leftovers(tmp_path) == []
