"""图片水印识别与去除：跨页重复小图命中，正文大图不误删。"""

from __future__ import annotations

import pytest

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.operations.handlers import remove_image_watermark
from convert_tool.infrastructure.operations.image_watermark import (
    detect_watermarks,
    remove_image_watermarks,
)

WATERMARK_RECT = (500.0, 780.0, 540.0, 800.0)
BODY_RECT = (50.0, 60.0, 550.0, 700.0)
UNIQUE_RECT = (100.0, 100.0, 140.0, 120.0)


def _make_png(path, size=(40, 20), color=(200, 30, 30)):
    from PIL import Image

    Image.new("RGB", size, color).save(path)


def _make_scanned_pdf(path, tmp_path, pages: int = 3):
    """每页贴一张正文大图 + 同位置小图角标；首页再多一张孤立小图。"""
    import pymupdf

    watermark = tmp_path / "mark.png"
    body = tmp_path / "body.png"
    unique = tmp_path / "unique.png"
    _make_png(watermark)
    _make_png(body, size=(400, 500), color=(250, 250, 250))
    _make_png(unique, size=(40, 20), color=(30, 30, 200))

    document = pymupdf.open()
    for index in range(pages):
        page = document.new_page()
        page.insert_text((72, 40), f"page {index + 1}")
        page.insert_image(pymupdf.Rect(*BODY_RECT), filename=str(body))
        page.insert_image(pymupdf.Rect(*WATERMARK_RECT), filename=str(watermark))
        if index == 0:
            page.insert_image(pymupdf.Rect(*UNIQUE_RECT), filename=str(unique))
    document.save(path)
    document.close()
    return path


def _image_rects(path) -> list[list[tuple[float, float, float, float]]]:
    import pymupdf

    document = pymupdf.open(path)
    try:
        rects = []
        for page in document:
            page_rects = []
            for image in page.get_images(full=True):
                for rect in page.get_image_rects(image[0]):
                    page_rects.append((rect.x0, rect.y0, rect.x1, rect.y1))
            rects.append(page_rects)
        return rects
    finally:
        document.close()


def _overlaps(rect, other) -> bool:
    return not (
        rect[2] <= other[0] or other[2] <= rect[0] or rect[3] <= other[1] or other[3] <= rect[1]
    )


def test_detect_watermark_hits_repeated_small_image(tmp_path):
    import pymupdf

    pdf = _make_scanned_pdf(tmp_path / "in.pdf", tmp_path)
    document = pymupdf.open(pdf)
    try:
        hits = detect_watermarks(document)
    finally:
        document.close()

    assert set(hits) == {0, 1, 2}
    assert all(len(rects) == 1 for rects in hits.values())
    for rects in hits.values():
        assert rects[0] == pytest.approx(WATERMARK_RECT, abs=0.5)


def test_detect_ignores_body_images_and_single_page_images(tmp_path):
    import pymupdf

    pdf = _make_scanned_pdf(tmp_path / "in.pdf", tmp_path)
    document = pymupdf.open(pdf)
    try:
        hits = detect_watermarks(document)
    finally:
        document.close()

    for rects in hits.values():
        for rect in rects:
            assert not _overlaps(rect, BODY_RECT)
            assert not _overlaps(rect, UNIQUE_RECT)


def test_remove_image_watermark_covers_repeated_image(tmp_path):
    pdf = _make_scanned_pdf(tmp_path / "in.pdf", tmp_path)
    out = tmp_path / "out.pdf"

    removed = remove_image_watermarks([pdf], out, 2, 0.35, 0.2)

    assert removed == 3
    for page_rects in _image_rects(out):
        assert not any(_overlaps(rect, WATERMARK_RECT) for rect in page_rects)


def test_remove_image_watermark_keeps_body_and_unique_images(tmp_path):
    pdf = _make_scanned_pdf(tmp_path / "in.pdf", tmp_path)
    out = tmp_path / "out.pdf"

    remove_image_watermarks([pdf], out, 2, 0.35, 0.2)

    pages = _image_rects(out)
    assert any(_overlaps(rect, BODY_RECT) for rect in pages[0])
    assert any(_overlaps(rect, UNIQUE_RECT) for rect in pages[0])


def test_min_pages_threshold_is_respected(tmp_path):
    pdf = _make_scanned_pdf(tmp_path / "in.pdf", tmp_path, pages=2)

    assert remove_image_watermarks([pdf], tmp_path / "keep.pdf", 3, 0.35, 0.2) == 0
    assert remove_image_watermarks([pdf], tmp_path / "drop.pdf", 2, 0.35, 0.2) == 2


def test_max_width_ratio_can_exclude_watermark(tmp_path):
    pdf = _make_scanned_pdf(tmp_path / "in.pdf", tmp_path)

    assert remove_image_watermarks([pdf], tmp_path / "out.pdf", 2, 0.05, 0.2) == 0


def test_handler_reports_missing_watermark(tmp_path):
    pdf = _make_scanned_pdf(tmp_path / "in.pdf", tmp_path, pages=1)

    with pytest.raises(InvalidOperationInputError, match="未检测到"):
        remove_image_watermark([pdf], tmp_path / "out.pdf", {})


def test_handler_rejects_invalid_params(tmp_path):
    pdf = _make_scanned_pdf(tmp_path / "in.pdf", tmp_path)

    with pytest.raises(InvalidOperationInputError, match="min_pages"):
        remove_image_watermark([pdf], tmp_path / "out.pdf", {"min_pages": "1"})
    with pytest.raises(InvalidOperationInputError, match="max_width_ratio"):
        remove_image_watermark([pdf], tmp_path / "out.pdf", {"max_width_ratio": "abc"})


def test_operation_is_registered():
    from convert_tool.domain.value_objects import OperationType
    from convert_tool.infrastructure.operations.factory import build_operation_registry

    registry = build_operation_registry()
    capability = registry.require(OperationType.REMOVE_IMAGE_WATERMARK)
    assert capability.label.startswith("去除图片水印")
    assert capability.result_format.value == "pdf"
    assert capability.min_files == 1 and capability.max_files == 1
    assert capability.category == "页面与版面"
