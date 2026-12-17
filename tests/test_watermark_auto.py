"""水印自动识别与去除：扫描件图片角标、文字水印，正文不误删。"""

from __future__ import annotations

import pytest

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.operations.image_watermark import detect_watermarks
from convert_tool.infrastructure.operations.pages import add_watermark
from convert_tool.infrastructure.operations.params import CleanupParams
from convert_tool.infrastructure.operations.security import remove_watermark
from convert_tool.infrastructure.operations.watermark_auto import detect_text_watermarks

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


def test_auto_removes_image_watermark_without_any_params(tmp_path):
    """扫描件只给 PDF，不给参数，也要能去掉角标水印。"""
    pdf = _make_scanned_pdf(tmp_path / "in.pdf", tmp_path)
    out = tmp_path / "out.pdf"

    remove_watermark([pdf], out, CleanupParams.from_mapping({}))

    for page_rects in _image_rects(out):
        assert not any(_overlaps(rect, WATERMARK_RECT) for rect in page_rects)


def test_auto_keeps_body_and_unique_images(tmp_path):
    pdf = _make_scanned_pdf(tmp_path / "in.pdf", tmp_path)
    out = tmp_path / "out.pdf"

    remove_watermark([pdf], out, CleanupParams.from_mapping({}))

    pages = _image_rects(out)
    assert any(_overlaps(rect, BODY_RECT) for rect in pages[0])
    assert any(_overlaps(rect, UNIQUE_RECT) for rect in pages[0])


def test_auto_detects_text_watermark(tmp_path):
    pdf = tmp_path / "in.pdf"
    from_pages = _make_text_pdf(pdf, pages=3)
    with_watermark = tmp_path / "wm.pdf"
    add_watermark([from_pages], with_watermark, {"text": "内部资料", "opacity": "20"})

    out = tmp_path / "out.pdf"
    remove_watermark([with_watermark], out, CleanupParams.from_mapping({}))

    import pymupdf

    opened = pymupdf.open(out)
    try:
        for page in opened:
            assert "内部资料" not in page.get_text()
    finally:
        opened.close()


def test_repeated_body_text_is_not_treated_as_watermark(tmp_path):
    """跨页重复的正文（横排、常规字号、黑色）不算水印。"""
    import pymupdf

    pdf = _make_text_pdf(tmp_path / "in.pdf", pages=3)
    document = pymupdf.open(pdf)
    try:
        assert detect_text_watermarks(document) == {}
    finally:
        document.close()

    with pytest.raises(InvalidOperationInputError, match="未检测到水印"):
        remove_watermark([pdf], tmp_path / "out.pdf", CleanupParams.from_mapping({}))
    assert "BODY CONTENT" in pymupdf.open(pdf)[0].get_text()


def _make_text_pdf(path, pages: int = 3):
    import pymupdf

    document = pymupdf.open()
    for _ in range(pages):
        document.new_page().insert_text((72, 72), "BODY CONTENT", fontsize=14)
    document.save(path)
    document.close()
    return path


def test_min_pages_threshold_is_respected(tmp_path):
    pdf = _make_scanned_pdf(tmp_path / "in.pdf", tmp_path, pages=2)

    with pytest.raises(InvalidOperationInputError, match="未检测到水印"):
        remove_watermark(
            [pdf], tmp_path / "out.pdf", CleanupParams.from_mapping({"min_pages": "3"})
        )

    remove_watermark([pdf], tmp_path / "ok.pdf", CleanupParams.from_mapping({"min_pages": "2"}))
    for page_rects in _image_rects(tmp_path / "ok.pdf"):
        assert not any(_overlaps(rect, WATERMARK_RECT) for rect in page_rects)


def test_typed_text_missing_falls_back_to_auto_detection(tmp_path):
    """用户把图片水印上的字当成水印文字输入（扫描件无文本层），应自动回退而不是报错。"""
    pdf = _make_scanned_pdf(tmp_path / "in.pdf", tmp_path)
    out = tmp_path / "out.pdf"

    remove_watermark([pdf], out, CleanupParams.from_mapping({"text": "cs全能扫描王"}))

    for page_rects in _image_rects(out):
        assert not any(_overlaps(rect, WATERMARK_RECT) for rect in page_rects)


def test_typed_text_missing_and_no_watermark_explains_text_layer(tmp_path):
    pdf = _make_text_pdf(tmp_path / "in.pdf", pages=2)

    with pytest.raises(InvalidOperationInputError, match="文本层没有"):
        remove_watermark(
            [pdf], tmp_path / "out.pdf", CleanupParams.from_mapping({"text": "cs全能扫描王"})
        )


def test_manifest_text_watermark_can_still_be_forced(tmp_path):
    """手动指定水印文字时按文本删除，不做自动判定。"""
    import pymupdf

    pdf = _make_text_pdf(tmp_path / "in.pdf", pages=1)
    marked = tmp_path / "marked.pdf"
    document = pymupdf.open(pdf)
    page = document[0]
    page.insert_text((72, 150), "WATERMARK_A", fontsize=20, fill_opacity=0.3)
    page.insert_text((72, 200), "WATERMARK_B", fontsize=20, fill_opacity=0.3)
    document.save(marked)
    document.close()

    out = tmp_path / "out.pdf"
    remove_watermark(
        [marked], out, CleanupParams.from_mapping({"text": "WATERMARK_A, WATERMARK_B"})
    )

    text = pymupdf.open(out)[0].get_text()
    assert "WATERMARK_A" not in text and "WATERMARK_B" not in text
    assert "BODY CONTENT" in text


def test_operation_is_registered_once():
    from convert_tool.domain.value_objects import OperationType
    from convert_tool.infrastructure.operations.factory import build_operation_registry

    registry = build_operation_registry()
    capability = registry.require(OperationType.CONTENT_CLEANUP)
    assert capability.label.startswith("清除内容")
    assert capability.result_format.value == "pdf"
    assert capability.min_files == 1 and capability.max_files == 1
    assert capability.category == "安全与表单"
    assert {item.operation.value for item in registry.capabilities()} == {
        "manage_pages",
        "split_pdf",
        "rotate_pdf",
        "crop_pdf",
        "add_page_numbers",
        "add_watermark",
        "images_to_pdf",
        "merge_documents",
        "merge_documents_images",
        "merge_word",
        "merge_presentation",
        "image_collage",
        "pdf_optimize",
        "pdf_password",
        "content_cleanup",
        "fill_pdf_form",
        "pdf_edit_text",
        "pdf_edit_content",
        "pdf_annotations",
        "pdf_compare",
        "pdf_outline",
        "extract_fields",
        "invoice_ledger",
        "classify_archive",
    }
