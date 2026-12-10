"""PDF 自动大纲：层级提取、页码、边界报错。"""

from __future__ import annotations

import pymupdf
import pytest

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.operations.compare import generate_outline


def _build(path):
    document = pymupdf.open()
    first = document.new_page(width=595, height=842)
    first.insert_text((72, 70), "Report 2026", fontsize=20)
    first.insert_text((72, 130), "1. Introduction", fontsize=14)
    for index in range(4):
        first.insert_text((72, 170 + index * 24), f"Intro body line {index} here", fontsize=10)
    second = document.new_page(width=595, height=842)
    second.insert_text((72, 70), "2. Results", fontsize=14)
    for index in range(4):
        second.insert_text((72, 130 + index * 24), f"Result body {index} here", fontsize=10)
    document.save(str(path))
    document.close()


def test_generate_outline_levels_and_pages(tmp_path):
    source = tmp_path / "doc.pdf"
    _build(source)
    target = tmp_path / "outline.md"
    generate_outline([source], target)

    text = target.read_text(encoding="utf-8")
    assert "# Report 2026（第 1 页）" in text
    assert "## 1. Introduction（第 1 页）" in text
    assert "## 2. Results（第 2 页）" in text


def test_generate_outline_rejects_missing_text_layer(tmp_path):
    source = tmp_path / "scan.pdf"
    document = pymupdf.open()
    page = document.new_page()
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40))
    pix.set_rect(pix.irect, (200, 200, 200))
    page.insert_image(page.rect, stream=pix.tobytes("png"))
    document.save(str(source))
    document.close()

    with pytest.raises(InvalidOperationInputError):
        generate_outline([source], tmp_path / "out.md")
