"""混合合并（任意来源 → 一份 PDF）与多图合成一张。"""

from __future__ import annotations

import pytest

from convert_tool.domain.exceptions import ConversionError, InvalidOperationInputError
from convert_tool.infrastructure.operations.merge import (
    image_collage,
    merge_documents,
    merge_documents_images,
)


def _png(path, size, color):
    from PIL import Image

    Image.new("RGB", size, color).save(path)
    return path


def _pdf(path, pages: int = 1):
    import pymupdf

    document = pymupdf.open()
    for index in range(pages):
        page = document.new_page(width=300, height=400)
        page.insert_text((40, 60), f"page {index + 1}", fontsize=12)
    document.save(path)
    document.close()
    return path


def test_merge_pdf_and_image_keeps_page_count_and_bookmarks(tmp_path):
    first = _pdf(tmp_path / "a.pdf", pages=2)
    second = _png(tmp_path / "b.png", (200, 300), "red")
    out = tmp_path / "merged.pdf"

    merge_documents([first, second], out)

    import pymupdf

    merged = pymupdf.open(out)
    try:
        assert merged.page_count == 3
        titles = [entry[1] for entry in merged.get_toc()]
        assert titles == ["a", "b"]
    finally:
        merged.close()


def test_merge_documents_images_zips_one_image_per_page(tmp_path):
    """混合合并出图：页序/页数与 PDF 版一致，每页一张图片，打包成 ZIP。"""
    import zipfile

    first = _pdf(tmp_path / "a.pdf", pages=2)
    second = _png(tmp_path / "b.png", (200, 300), "red")
    pdf_out = tmp_path / "merged.pdf"
    merge_documents([first, second], pdf_out)

    for fmt, ext in (("png", "png"), ("jpg", "jpg")):
        out = tmp_path / f"merged_{fmt}.zip"
        merge_documents_images([first, second], out, {"format": fmt, "dpi": "96"})
        with zipfile.ZipFile(out) as archive:
            names = sorted(archive.namelist())
        assert names == [f"page_00{i}.{ext}" for i in (1, 2, 3)]


def test_merge_documents_images_respects_dpi(tmp_path):
    import zipfile

    from PIL import Image

    out = tmp_path / "out.zip"
    source = _pdf(tmp_path / "one.pdf", pages=1)
    merge_documents_images([source], out, {"format": "png", "dpi": "72"})
    with zipfile.ZipFile(out) as archive:
        payload = archive.read("page_001.png")
    # 72 dpi 下 300×400 pt 的页面约 300×400 像素
    assert 280 <= Image.open(__import__("io").BytesIO(payload)).width <= 320


def test_merge_rejects_unsupported_source(tmp_path):
    weird = tmp_path / "note.xyz"
    weird.write_text("x", encoding="utf-8")

    with pytest.raises(InvalidOperationInputError) as error:
        merge_documents([weird], tmp_path / "o.pdf")
    assert "不支持" in str(error.value)


def test_merge_without_sources_is_rejected(tmp_path):
    with pytest.raises(InvalidOperationInputError):
        merge_documents([], tmp_path / "o.pdf")


def test_merge_office_without_suite_gives_actionable_error(tmp_path, monkeypatch):
    import convert_tool.infrastructure.operations.merge as module

    class _NoEngine:
        def supports(self, _format) -> bool:
            return False

    monkeypatch.setattr(module, "_engine_factory", lambda: _NoEngine())
    docx = tmp_path / "a.docx"
    docx.write_bytes(b"pk")

    with pytest.raises(ConversionError) as error:
        merge_documents([docx], tmp_path / "o.pdf")
    assert "Office" in str(error.value) or "WPS" in str(error.value)


def test_collage_grid_uses_square_layout(tmp_path):
    from PIL import Image

    sources = [
        _png(tmp_path / f"{index}.png", (100 + index * 10, 80), "white") for index in range(4)
    ]
    out = tmp_path / "collage.png"

    image_collage(sources, out, {"gap": 10})

    with Image.open(out) as image:
        assert image.width > 200 and image.height > 160
        # 2×2 网格：宽 = 2*cell + 3*gap
        cell = 130
        assert image.width == 2 * cell + 3 * 10


def test_collage_vertical_single_column(tmp_path):
    from PIL import Image

    sources = [_png(tmp_path / f"v{index}.png", (120, 60), "white") for index in range(3)]
    out = tmp_path / "vertical.png"

    image_collage(sources, out, {"direction": "vertical", "gap": 0})

    with Image.open(out) as image:
        assert image.width == 120
        assert image.height == 180


def test_collage_requires_two_images(tmp_path):
    with pytest.raises(InvalidOperationInputError):
        image_collage([_png(tmp_path / "one.png", (10, 10), "white")], tmp_path / "o.png")


def test_collage_respects_background_and_jpeg_target(tmp_path):
    from PIL import Image

    sources = [_png(tmp_path / f"j{index}.png", (40, 40), "white") for index in range(2)]
    out = tmp_path / "out.jpg"

    image_collage(sources, out, {"gap": 4, "background": "#000000"})

    with Image.open(out) as image:
        assert image.format == "JPEG"
        assert image.getpixel((2, 2)) == pytest.approx((0, 0, 0), abs=12)
