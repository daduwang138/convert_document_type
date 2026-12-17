"""P1-2 页面操作补齐：插空白页、清空白页、N-up 拼版、书签编辑。"""

from __future__ import annotations

import pytest

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.operations.pages import manage_pages


def _make_pdf(path, contents: list[str]):
    import pymupdf

    document = pymupdf.open()
    for text in contents:
        page = document.new_page()
        if text:
            page.insert_text((72, 72), text)
    document.save(path)
    document.close()


def _open(path):
    import pymupdf

    return pymupdf.open(path)


def test_insert_blank_pages_after_selected_pages(tmp_path):
    source = tmp_path / "in.pdf"
    target = tmp_path / "out.pdf"
    _make_pdf(source, ["one", "two", "three"])
    manage_pages([source], target, {"action": "insert_blank", "pages": "1,3", "count": "2"})
    document = _open(target)
    try:
        assert document.page_count == 7
        texts = [page.get_text().strip() for page in document]
        assert texts == ["one", "", "", "two", "three", "", ""]
    finally:
        document.close()


def test_remove_blank_pages_detects_text_and_keeps_content(tmp_path):
    source = tmp_path / "in.pdf"
    target = tmp_path / "out.pdf"
    _make_pdf(source, ["keep1", "", "", "keep2"])
    manage_pages([source], target, {"action": "remove_blank"})
    document = _open(target)
    try:
        assert document.page_count == 2
        assert [page.get_text().strip() for page in document] == ["keep1", "keep2"]
    finally:
        document.close()


def test_remove_blank_rejects_all_blank_document(tmp_path):
    source = tmp_path / "blank.pdf"
    target = tmp_path / "out.pdf"
    _make_pdf(source, ["", ""])
    with pytest.raises(InvalidOperationInputError, match="空白页"):
        manage_pages([source], target, {"action": "remove_blank"})


def test_nup_two_pages_per_sheet_landscape(tmp_path):
    source = tmp_path / "in.pdf"
    target = tmp_path / "out.pdf"
    _make_pdf(source, ["p1", "p2", "p3"])
    manage_pages([source], target, {"action": "nup", "per_sheet": "2"})
    document = _open(target)
    try:
        assert document.page_count == 2
        first = document[0]
        assert first.rect.width > first.rect.height
        text = first.get_text()
        assert "p1" in text and "p2" in text
        assert "p3" in document[1].get_text()
    finally:
        document.close()


def test_nup_rejects_unsupported_grid(tmp_path):
    source = tmp_path / "in.pdf"
    _make_pdf(source, ["p1", "p2"])
    with pytest.raises(InvalidOperationInputError, match="per_sheet"):
        manage_pages([source], tmp_path / "o.pdf", {"action": "nup", "per_sheet": "3"})


def test_toc_edits_bookmarks_and_validates_pages(tmp_path):
    source = tmp_path / "in.pdf"
    target = tmp_path / "out.pdf"
    _make_pdf(source, ["p1", "p2", "p3"])
    payload = '[{"title":"第一章","page":1,"level":1},{"title":"第二节","page":3,"level":2}]'
    manage_pages([source], target, {"action": "toc", "toc": payload})
    document = _open(target)
    try:
        assert document.get_toc() == [[1, "第一章", 1], [2, "第二节", 3]]
    finally:
        document.close()
    with pytest.raises(InvalidOperationInputError, match="超出范围"):
        manage_pages(
            [source], tmp_path / "bad.pdf", {"action": "toc", "toc": '[{"title":"x","page":9}]'}
        )
    with pytest.raises(InvalidOperationInputError, match="toc"):
        manage_pages([source], tmp_path / "empty.pdf", {"action": "toc"})


def test_poster_splits_page_with_overlap_and_keeps_text_selectable(tmp_path):
    source = tmp_path / "in.pdf"
    target = tmp_path / "out.pdf"
    _make_pdf(source, ["poster-text"])
    manage_pages(
        [source],
        target,
        {"action": "poster", "rows": "2", "cols": "2", "overlap_mm": "5"},
    )
    document = _open(target)
    try:
        assert document.page_count == 4
        # A4 595×842pt 切 2×2 后每块 297.5×421pt，5mm 重叠让每块单边多约 14.17pt。
        assert all(page.rect.width > 310 for page in document)
        assert all(page.rect.height > 430 for page in document)
        assert any("poster-text" in page.get_text() for page in document)
    finally:
        document.close()


def test_poster_rejects_single_tile(tmp_path):
    source = tmp_path / "in.pdf"
    _make_pdf(source, ["p1"])
    with pytest.raises(InvalidOperationInputError, match="rows"):
        manage_pages([source], tmp_path / "o.pdf", {"action": "poster", "rows": "1", "cols": "1"})


def _scanned_pdf(path, angle: float, include_text_page: bool = False):
    import pymupdf
    from PIL import Image, ImageDraw

    image = Image.new("L", (800, 1000), 255)
    draw = ImageDraw.Draw(image)
    for y in range(100, 900, 40):
        draw.rectangle([100, y, 650, y + 10], fill=0)
    rotated = image.rotate(angle, resample=Image.Resampling.BILINEAR, fillcolor=255)
    png = path.with_suffix(".png")
    rotated.save(png)
    document = pymupdf.open()
    if include_text_page:
        page = document.new_page(width=595, height=842)
        page.insert_text((72, 100), "keep-text", fontsize=12)
    scan = document.new_page(width=595, height=842)
    scan.insert_image(pymupdf.Rect(0, 0, 595, 842), filename=str(png))
    document.save(str(path))
    document.close()


def test_deskew_corrects_skewed_scan_and_keeps_selected_other_page(tmp_path):
    import io

    import pymupdf
    from PIL import Image

    from convert_tool.infrastructure.operations.pages import _estimate_skew_correction

    source = tmp_path / "scan.pdf"
    _scanned_pdf(source, 5.0, include_text_page=True)
    target = tmp_path / "deskewed.pdf"
    manage_pages([source], target, {"action": "deskew", "pages": "2"})
    document = pymupdf.open(str(target))
    try:
        assert "keep-text" in document[0].get_text()
        second = document[1]
        images = second.get_images(full=True)
        assert images
        payload = document.extract_image(images[0][0])
        out_image = Image.open(io.BytesIO(payload["image"])).convert("L")
        residual = _estimate_skew_correction(out_image)
        assert abs(residual) < 1.0
    finally:
        document.close()


def test_deskew_skips_straight_native_pages_without_rasterizing(tmp_path):
    source = tmp_path / "native.pdf"
    target = tmp_path / "same.pdf"
    _make_pdf(source, ["one", "two"])
    manage_pages([source], target, {"action": "deskew"})
    document = _open(target)
    try:
        assert "one" in document[0].get_text()
        assert "two" in document[1].get_text()
    finally:
        document.close()


def test_unknown_action_lists_new_actions(tmp_path):
    source = tmp_path / "in.pdf"
    _make_pdf(source, ["p1"])
    with pytest.raises(InvalidOperationInputError, match="insert_blank"):
        manage_pages([source], tmp_path / "o.pdf", {"action": "bogus"})
