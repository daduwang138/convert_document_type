from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import formula_service  # noqa: E402


def _formula_png() -> bytes:
    import pymupdf

    document = pymupdf.open()
    page = document.new_page(width=460, height=110)
    page.insert_text((18, 72), "E = mc^2", fontsize=30)
    payload = page.get_pixmap(
        matrix=pymupdf.Matrix(2.5, 2.5), alpha=False
    ).tobytes("png")
    document.close()
    return payload


def test_formula_service_parse_image_returns_latex():
    from pix2tex.cli import LatexOCR

    model = LatexOCR()

    latex = formula_service.parse_image(model, _formula_png())

    assert "E" in latex
