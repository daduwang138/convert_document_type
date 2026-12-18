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
