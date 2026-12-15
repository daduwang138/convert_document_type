"""图片互转（P1）与图片转 PDF 位流直嵌（P2）。"""

from __future__ import annotations

import zipfile

import pymupdf
import pytest
from PIL import Image

from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.image import ImageToPdfConverter
from convert_tool.infrastructure.converters.image_formats import PillowImageConverter


def _ctx(source, source_format, target, target_format) -> ConversionContext:
    return ConversionContext(
        key=ConversionKey(FileFormat(source_format), FileFormat(target_format)),
        source_path=source,
        target_path=target,
    )


def test_transparent_png_to_jpg_composites_white(tmp_path):
    source = tmp_path / "a.png"
    Image.new("RGBA", (20, 20), (255, 0, 0, 0)).save(source)
    target = tmp_path / "a.jpg"

    PillowImageConverter("jpg").convert(_ctx(source, "png", target, "jpg"))

    with Image.open(target) as result:
        assert result.format == "JPEG"
        assert result.mode == "RGB"
        # 全透明像素合成白底，而不是默认的黑色
        assert result.getpixel((10, 10)) == pytest.approx((255, 255, 255), abs=2)


def test_exif_orientation_is_applied(tmp_path):
    source = tmp_path / "rotated.jpg"
    exif = Image.Exif()
    exif[0x0112] = 6  # 顺时针旋转 90°
    Image.new("RGB", (40, 20), "white").save(source, exif=exif)
    target = tmp_path / "out.png"

    PillowImageConverter("png").convert(_ctx(source, "jpg", target, "png"))

    with Image.open(target) as result:
        assert result.size == (20, 40)


def test_dpi_is_carried_over(tmp_path):
    source = tmp_path / "scan.png"
    Image.new("RGB", (30, 30), "white").save(source, dpi=(300, 300))
    target = tmp_path / "scan.jpg"

    PillowImageConverter("jpg").convert(_ctx(source, "png", target, "jpg"))

    with Image.open(target) as result:
        assert result.info.get("dpi") == pytest.approx((300, 300), abs=1)


def test_multiframe_tiff_becomes_zip(tmp_path):
    source = tmp_path / "multi.tiff"
    first = Image.new("RGB", (10, 10), "red")
    second = Image.new("RGB", (10, 10), "blue")
    first.save(source, format="TIFF", save_all=True, append_images=[second])
    target = tmp_path / "out.png"

    extension = PillowImageConverter("png").convert(_ctx(source, "tiff", target, "png"))

    assert extension == ".zip"
    with zipfile.ZipFile(target) as archive:
        assert archive.namelist() == ["image_001.png", "image_002.png"]


def test_lossless_roundtrip_keeps_pixels(tmp_path):
    source = tmp_path / "a.png"
    image = Image.new("RGB", (16, 16), (10, 20, 30))
    image.putpixel((0, 0), (200, 100, 50))
    image.save(source)
    target = tmp_path / "a.bmp"

    PillowImageConverter("bmp").convert(_ctx(source, "png", target, "bmp"))

    with Image.open(target) as result:
        assert result.convert("RGB").getpixel((0, 0)) == (200, 100, 50)


def test_webp_target(tmp_path):
    from PIL import features

    if not features.check("webp"):
        pytest.skip("当前 Pillow 未编译 WebP 支持")
    source = tmp_path / "a.png"
    Image.new("RGB", (12, 12), "green").save(source)
    target = tmp_path / "a.webp"

    PillowImageConverter("webp").convert(_ctx(source, "png", target, "webp"))

    with Image.open(target) as result:
        assert result.format == "WEBP"


def test_image_to_pdf_embeds_original_jpeg_stream(tmp_path):
    """P2：JPEG 应原样嵌入（DCTDecode），而不是被重编码。"""
    source = tmp_path / "photo.jpg"
    Image.new("RGB", (400, 300), (200, 120, 40)).save(source, quality=95)
    target = tmp_path / "photo.pdf"

    ImageToPdfConverter().convert(_ctx(source, "jpg", target, "pdf"))

    document = pymupdf.open(target)
    try:
        images = document[0].get_images(full=True)
        assert len(images) == 1
        assert document.extract_image(images[0][0])["ext"] == "jpeg"
    finally:
        document.close()


def test_image_to_pdf_page_size_follows_dpi(tmp_path):
    source = tmp_path / "scan.png"
    Image.new("RGB", (300, 300), "white").save(source, dpi=(300, 300))
    target = tmp_path / "scan.pdf"

    ImageToPdfConverter().convert(_ctx(source, "png", target, "pdf"))

    document = pymupdf.open(target)
    try:
        rect = document[0].rect
        assert rect.width == pytest.approx(72, abs=1)
        assert rect.height == pytest.approx(72, abs=1)
    finally:
        document.close()


def test_image_conversions_are_registered():
    from convert_tool.infrastructure.converters.factory import build_converter_registry

    registry = build_converter_registry()
    keys = {item.key for item in registry.capabilities()}
    formats = ("png", "jpg", "bmp", "tiff", "webp")
    expected = {
        ConversionKey(FileFormat(source), FileFormat(target))
        for source in formats
        for target in formats
        if source != target
    }

    assert expected <= keys


def test_heic_conversions_are_registered():
    from convert_tool.infrastructure.converters.factory import build_converter_registry

    registry = build_converter_registry()
    keys = {item.key for item in registry.capabilities()}
    expected = {
        ConversionKey(FileFormat("heic"), FileFormat(target))
        for target in ("png", "jpg", "bmp", "tiff", "webp", "pdf", "xlsx")
    }

    assert expected <= keys
    # HEIF 是 HEIC 的常见别名，应归一化到同一条能力。
    assert FileFormat("heif") == FileFormat("heic")


def test_heic_to_png_and_pdf(tmp_path):
    pytest.importorskip("pillow_heif")
    from convert_tool.infrastructure.image_support import register_heif_support

    register_heif_support()
    source = tmp_path / "a.heic"
    Image.new("RGB", (24, 16), (12, 34, 56)).save(source, format="HEIF")
    png_target = tmp_path / "a.png"
    pdf_target = tmp_path / "a.pdf"

    PillowImageConverter("png").convert(_ctx(source, "heic", png_target, "png"))
    ImageToPdfConverter().convert(_ctx(source, "heic", pdf_target, "pdf"))

    with Image.open(png_target) as result:
        assert result.size == (24, 16)
    document = pymupdf.open(pdf_target)
    try:
        assert document.page_count == 1
        images = document[0].get_images(full=True)
        assert document.extract_image(images[0][0])["ext"] == "png"
    finally:
        document.close()


def test_webp_to_pdf_embeds_png_bitstream(tmp_path):
    """PyMuPDF 不认 WEBP 容器：必须经 Pillow 转 PNG 位流再嵌入，否则报 FzErrorFormat。"""
    if "webp" not in [name.lower() for name in Image.registered_extensions().values()]:
        pytest.skip("当前 Pillow 未编译 WEBP 支持")
    source = tmp_path / "a.webp"
    Image.new("RGB", (32, 24), (200, 30, 60)).save(source, format="WEBP")
    target = tmp_path / "a.pdf"

    ImageToPdfConverter().convert(_ctx(source, "webp", target, "pdf"))

    document = pymupdf.open(target)
    try:
        assert document.page_count == 1
        images = document[0].get_images(full=True)
        assert images and document.extract_image(images[0][0])["ext"] == "png"
        assert document[0].rect.height > 0
    finally:
        document.close()
