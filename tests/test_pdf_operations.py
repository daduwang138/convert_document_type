"""PDF 页面级操作：页码、旋转、裁剪、水印。"""

from __future__ import annotations

import pytest

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.domain.value_objects import OperationType
from convert_tool.infrastructure.operations.factory import build_operation_registry
from convert_tool.infrastructure.operations.handlers import (
    add_page_numbers,
    add_watermark,
    crop_pdf,
    remove_watermark,
    rotate_pdf,
)


def _make_pdf(path, pages: int = 2):
    import pymupdf

    document = pymupdf.open()
    for _ in range(pages):
        page = document.new_page()
        page.insert_text((72, 72), "content")
    document.save(path)
    document.close()


def _page_count(path) -> int:
    import pymupdf

    document = pymupdf.open(path)
    try:
        return document.page_count
    finally:
        document.close()


def _extract(path) -> str:
    import pymupdf

    document = pymupdf.open(path)
    try:
        return "".join(page.get_text() for page in document)
    finally:
        document.close()


def test_add_page_numbers_writes_numbers(tmp_path):
    pdf = tmp_path / "in.pdf"
    _make_pdf(pdf)
    out = tmp_path / "out.pdf"

    add_page_numbers([pdf], out, {"position": "bottom", "start": "5"})

    text = _extract(out)
    assert "5" in text and "6" in text
    assert _page_count(out) == 2


def test_add_page_numbers_rejects_bad_position(tmp_path):
    pdf = tmp_path / "in.pdf"
    _make_pdf(pdf)
    with pytest.raises(InvalidOperationInputError, match="position"):
        add_page_numbers([pdf], tmp_path / "out.pdf", {"position": "middle"})


def test_rotate_pdf_changes_rotation(tmp_path):
    import pymupdf

    pdf = tmp_path / "in.pdf"
    _make_pdf(pdf)
    out = tmp_path / "out.pdf"

    rotate_pdf([pdf], out, {"angle": "90"})

    document = pymupdf.open(out)
    try:
        assert all(page.rotation == 90 for page in document)
    finally:
        document.close()


def test_rotate_pdf_rejects_non_right_angle(tmp_path):
    pdf = tmp_path / "in.pdf"
    _make_pdf(pdf)
    with pytest.raises(InvalidOperationInputError, match="90"):
        rotate_pdf([pdf], tmp_path / "out.pdf", {"angle": "45"})


def test_crop_pdf_changes_page_rect(tmp_path):
    import pymupdf

    pdf = tmp_path / "in.pdf"
    _make_pdf(pdf)
    out = tmp_path / "out.pdf"
    original = pymupdf.open(pdf)[0].rect

    crop_pdf([pdf], out, {"left": "10", "top": "20", "right": "10", "bottom": "20"})

    document = pymupdf.open(out)
    try:
        cropped = document[0].rect
        assert cropped.width < original.width
        assert cropped.height < original.height
    finally:
        document.close()


def test_add_watermark_embeds_text(tmp_path):
    pdf = tmp_path / "in.pdf"
    _make_pdf(pdf)
    out = tmp_path / "out.pdf"

    add_watermark([pdf], out, {"text": "CONFIDENTIAL", "opacity": "20"})

    assert "CONFIDENTIAL" in _extract(out)


def test_remove_text_watermark_keeps_body_text(tmp_path):
    """斜向文字水印可被 search_for 命中并底层删除，正文保留。"""
    import pymupdf

    pdf = tmp_path / "in.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "BODY CONTENT", fontsize=14)
    doc.save(pdf)
    doc.close()
    with_watermark = tmp_path / "wm.pdf"
    add_watermark([pdf], with_watermark, {"text": "内部资料", "opacity": "20"})

    out = tmp_path / "clean.pdf"
    remove_watermark([with_watermark], out, {"text": "内部资料"})

    opened = pymupdf.open(out)
    try:
        text = opened[0].get_text()
        assert "内部资料" not in text
        assert "BODY CONTENT" in text
    finally:
        opened.close()


def test_remove_watermark_removes_multiple_needles(tmp_path):
    import pymupdf

    pdf = tmp_path / "in.pdf"
    _make_pdf(pdf, 1)
    marked = tmp_path / "marked.pdf"
    doc = pymupdf.open(pdf)
    page = doc[0]
    page.insert_text((72, 150), "WATERMARK_A", fontsize=20, fill_opacity=0.3)
    page.insert_text((72, 200), "WATERMARK_B", fontsize=20, fill_opacity=0.3)
    doc.save(marked)
    doc.close()

    out = tmp_path / "clean.pdf"
    remove_watermark([marked], out, {"text": "WATERMARK_A, WATERMARK_B"})

    text = pymupdf.open(out)[0].get_text()
    assert "WATERMARK_A" not in text and "WATERMARK_B" not in text
    assert "content" in text


def test_remove_watermark_requires_manual_text(tmp_path):
    pdf = tmp_path / "in.pdf"
    _make_pdf(pdf)
    with pytest.raises(InvalidOperationInputError, match="人工输入水印文字"):
        remove_watermark([pdf], tmp_path / "out.pdf", {})


def test_add_watermark_supports_chinese(tmp_path):
    pdf = tmp_path / "in.pdf"
    _make_pdf(pdf)
    out = tmp_path / "out.pdf"

    add_watermark([pdf], out, {"text": "内部资料", "opacity": "20"})

    assert "内部资料" in _extract(out)


def test_add_watermark_requires_text(tmp_path):
    pdf = tmp_path / "in.pdf"
    _make_pdf(pdf)
    with pytest.raises(InvalidOperationInputError, match="text"):
        add_watermark([pdf], tmp_path / "out.pdf", {})


def test_new_operations_are_registered_and_available():
    registry = build_operation_registry()
    operations = {item.operation for item in registry.capabilities()}
    assert {
        OperationType.ADD_PAGE_NUMBERS,
        OperationType.ROTATE_PDF,
        OperationType.CROP_PDF,
        OperationType.ADD_WATERMARK,
        OperationType.REMOVE_WATERMARK,
    } <= operations
