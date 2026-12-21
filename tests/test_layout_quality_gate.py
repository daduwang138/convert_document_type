from __future__ import annotations

from pathlib import Path

import pymupdf

from convert_tool.infrastructure.converters import layout_quality, page_guard


def _make_text_pdf(path: Path, lines: int = 110) -> None:
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    for index in range(lines):
        page.insert_text(
            (48, 36 + index * 7.2),
            f"中文版面质量行 {index:03d} alpha beta gamma",
            fontname="china-s",
            fontsize=6,
        )
    document.save(str(path))
    document.close()


def test_score_identical_pdf_is_high(tmp_path: Path) -> None:
    source = tmp_path / "source.pdf"
    rendered = tmp_path / "rendered.pdf"
    _make_text_pdf(source)
    _make_text_pdf(rendered)

    quality = layout_quality.score_pdf_pair(source, rendered)

    assert quality is not None
    assert quality.matched_lines >= 100
    assert quality.line_position >= 0.99
    assert quality.line_aligned >= 0.99
    assert quality.low_quality is False


def test_low_quality_threshold_requires_both_scores_and_volume() -> None:
    low = layout_quality.LayoutQuality(0.65, 0.23, 120, 10)
    assert low.low_quality is True

    only_position = layout_quality.LayoutQuality(0.65, 0.90, 120, 10)
    assert only_position.low_quality is False

    too_few_lines = layout_quality.LayoutQuality(0.20, 0.10, 20, 2)
    assert too_few_lines.low_quality is False


def test_enforce_quality_gate_falls_back_for_low_score(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "source.pdf"
    target = tmp_path / "target.docx"
    source.write_bytes(b"%PDF-1.4")
    target.write_bytes(b"docx")

    monkeypatch.setattr(page_guard, "rendered_docx_page_count", lambda _path: 16)
    monkeypatch.setattr(
        layout_quality,
        "assess_docx_layout",
        lambda _source, _target: layout_quality.LayoutQuality(0.65, 0.23, 120, 16),
    )

    fallback_calls = []

    def fake_fixed(*_args, **_kwargs):
        fallback_calls.append(True)
        return True

    monkeypatch.setattr(page_guard, "_fallback_fixed", fake_fixed)

    status = page_guard.enforce_page_count(
        source, target, 16, counter=lambda _path: 16, quality_gate=True
    )

    assert status == "fixed"
    assert fallback_calls == [True]


def test_enforce_quality_gate_keeps_good_flow(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "source.pdf"
    target = tmp_path / "target.docx"
    source.write_bytes(b"%PDF-1.4")
    target.write_bytes(b"docx")

    monkeypatch.setattr(page_guard, "rendered_docx_page_count", lambda _path: 16)
    monkeypatch.setattr(
        layout_quality,
        "assess_docx_layout",
        lambda _source, _target: layout_quality.LayoutQuality(0.92, 0.82, 500, 16),
    )

    def fail_fallback(*_args, **_kwargs):
        raise AssertionError("高质量 flow 不应回退")

    monkeypatch.setattr(page_guard, "_fallback_fixed", fail_fallback)

    status = page_guard.enforce_page_count(
        source, target, 16, counter=lambda _path: 16, quality_gate=True
    )

    assert status == "matched"


def test_enforce_without_gate_skips_quality_render(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "source.pdf"
    target = tmp_path / "target.docx"
    source.write_bytes(b"%PDF-1.4")
    target.write_bytes(b"docx")

    monkeypatch.setattr(page_guard, "rendered_docx_page_count", lambda _path: 16)

    def fail_assess(*_args, **_kwargs):
        raise AssertionError("未开启质量门时不应渲染评分")

    monkeypatch.setattr(layout_quality, "assess_docx_layout", fail_assess)

    status = page_guard.enforce_page_count(source, target, 16, counter=lambda _path: 16)

    assert status == "matched"


def _write_pdf(path: Path, pages: int) -> None:
    document = pymupdf.open()
    for _ in range(pages):
        document.new_page()
    document.save(str(path))
    document.close()


def test_quality_gate_uses_single_render_for_count_and_score(tmp_path: Path, monkeypatch) -> None:
    """默认核验器下，页数核验与版面评分共用同一次 Office 渲染，不再渲染两次。"""
    source = tmp_path / "source.pdf"
    target = tmp_path / "target.docx"
    _write_pdf(source, 1)
    target.write_bytes(b"docx")

    renders: list[Path] = []

    def fake_render(docx_path: Path, folder: Path) -> Path:
        renders.append(docx_path)
        rendered = folder / "rendered.pdf"
        _write_pdf(rendered, 1)
        return rendered

    scored: list[Path] = []

    def fake_score(source_pdf: Path, rendered_pdf: Path):
        assert source_pdf == source
        assert rendered_pdf.is_file(), "评分时共用的渲染 PDF 应仍然存在"
        scored.append(rendered_pdf)
        return layout_quality.LayoutQuality(0.95, 0.90, 500, 1)

    def fail_legacy_probe(_path: Path) -> int:
        raise AssertionError("共用渲染路径不应再调用旧的计页器")

    monkeypatch.setattr(page_guard, "_render_docx_to_pdf", fake_render)
    monkeypatch.setattr(layout_quality, "score_pdf_pair", fake_score)
    monkeypatch.setattr(page_guard, "rendered_docx_page_count", fail_legacy_probe)

    status = page_guard.enforce_page_count(source, target, 1, quality_gate=True)

    assert status == "matched"
    assert renders == [target]
    assert len(scored) == 1
    assert scored[0].name == "rendered.pdf"


def test_quality_gate_shared_render_page_mismatch_falls_back_once(
    tmp_path: Path, monkeypatch
) -> None:
    """共用渲染发现页数不一致时直接回退固定版式，不再二次渲染评分。"""
    source = tmp_path / "source.pdf"
    target = tmp_path / "target.docx"
    _write_pdf(source, 1)
    target.write_bytes(b"docx")

    renders: list[Path] = []

    def fake_render(docx_path: Path, folder: Path) -> Path:
        renders.append(docx_path)
        rendered = folder / "rendered.pdf"
        _write_pdf(rendered, 2)
        return rendered

    def fail_score(*_args, **_kwargs):
        raise AssertionError("页数不一致时不应进入版面评分")

    monkeypatch.setattr(page_guard, "_render_docx_to_pdf", fake_render)
    monkeypatch.setattr(layout_quality, "score_pdf_pair", fail_score)
    monkeypatch.setattr(page_guard, "_fallback_fixed", lambda *_args, **_kwargs: True)

    status = page_guard.enforce_page_count(source, target, 1, quality_gate=True)

    assert status == "fixed"
    assert len(renders) == 1


def test_quality_gate_shared_render_low_score_falls_back(tmp_path: Path, monkeypatch) -> None:
    """共用渲染评分过低时按原语义回退固定版式，且渲染只有一次。"""
    source = tmp_path / "source.pdf"
    target = tmp_path / "target.docx"
    _write_pdf(source, 1)
    target.write_bytes(b"docx")

    renders: list[Path] = []

    def fake_render(docx_path: Path, folder: Path) -> Path:
        renders.append(docx_path)
        rendered = folder / "rendered.pdf"
        _write_pdf(rendered, 1)
        return rendered

    monkeypatch.setattr(page_guard, "_render_docx_to_pdf", fake_render)
    monkeypatch.setattr(
        layout_quality,
        "score_pdf_pair",
        lambda _source, _rendered: layout_quality.LayoutQuality(0.65, 0.23, 120, 1),
    )
    fallbacks: list[bool] = []
    monkeypatch.setattr(
        page_guard, "_fallback_fixed", lambda *_args, **_kwargs: fallbacks.append(True) or True
    )

    status = page_guard.enforce_page_count(source, target, 1, quality_gate=True)

    assert status == "fixed"
    assert fallbacks == [True]
    assert len(renders) == 1


def test_quality_gate_without_office_engine_reports_unverified(tmp_path: Path, monkeypatch) -> None:
    """无渲染引擎时按未核验返回，不误触发质量评分或回退。"""
    source = tmp_path / "source.pdf"
    target = tmp_path / "target.docx"
    source.write_bytes(b"%PDF-1.4")
    target.write_bytes(b"docx")

    monkeypatch.setattr(page_guard, "_render_docx_to_pdf", lambda _docx, _folder: None)
    # 真实环境里渲染引擎不可用时，旧的计页器同样返回 None。
    monkeypatch.setattr(page_guard, "rendered_docx_page_count", lambda _path: None)

    def fail_score(*_args, **_kwargs):
        raise AssertionError("无渲染产物时不应评分")

    monkeypatch.setattr(layout_quality, "score_pdf_pair", fail_score)

    status = page_guard.enforce_page_count(source, target, 1, quality_gate=True)

    assert status == "unverified"
