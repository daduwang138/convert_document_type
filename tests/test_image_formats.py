"""图片互转（P1）与图片转 PDF 位流直嵌（P2）。"""

from __future__ import annotations

import struct
import zipfile
from pathlib import Path

import pymupdf
import pytest
from PIL import Image

from convert_tool.domain.value_objects import ConversionKey, FileFormat, ImageExportOptions
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.image import ImageToPdfConverter
from convert_tool.infrastructure.converters.image_formats import PillowImageConverter


def _ctx(
    source,
    source_format,
    target,
    target_format,
    options: ImageExportOptions | None = None,
) -> ConversionContext:
    return ConversionContext(
        key=ConversionKey(FileFormat(source_format), FileFormat(target_format)),
        source_path=source,
        target_path=target,
        image_options=options,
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
    formats = ("png", "jpg", "bmp", "tiff", "webp", "gif", "ico")
    expected = {
        ConversionKey(FileFormat(source), FileFormat(target))
        for source in formats
        for target in formats
        if source != target
    }

    assert expected <= keys


def test_gif_and_ico_roundtrip_and_alpha(tmp_path):
    source = tmp_path / "a.png"
    image = Image.new("RGBA", (20, 20), (255, 0, 0, 0))
    image.paste((0, 128, 255, 255), (0, 0, 10, 20))
    image.save(source)

    ico = tmp_path / "a.ico"
    PillowImageConverter("ico").convert(_ctx(source, "png", ico, "ico"))
    with Image.open(ico) as result:
        assert result.format == "ICO"
        assert result.size == (20, 20)
        assert result.convert("RGBA").getchannel("A").getextrema() == (0, 255)

    back = tmp_path / "back.png"
    PillowImageConverter("png").convert(_ctx(ico, "ico", back, "png"))
    with Image.open(back) as result:
        assert result.size == (20, 20)

    gif = tmp_path / "a.gif"
    PillowImageConverter("gif").convert(_ctx(source, "png", gif, "gif"))
    with Image.open(gif) as result:
        assert result.format == "GIF"
        assert result.mode == "P"
        assert result.info.get("transparency") is not None


def test_resize_rotate_flip_and_dpi_options(tmp_path):
    source = tmp_path / "a.png"
    Image.new("RGB", (40, 20), "white").save(source)
    resized = tmp_path / "small.png"
    PillowImageConverter("png").convert(
        _ctx(source, "png", resized, "png", ImageExportOptions(width=20))
    )
    with Image.open(resized) as result:
        assert result.size == (20, 10)

    rotated = tmp_path / "rot.jpg"
    PillowImageConverter("jpg").convert(
        _ctx(
            source,
            "png",
            rotated,
            "jpg",
            ImageExportOptions(rotate=90, dpi=300),
        )
    )
    with Image.open(rotated) as result:
        assert result.size == (20, 40)
        assert result.info.get("dpi") == pytest.approx((300, 300), abs=1)

    flipped = tmp_path / "flip.png"
    left_red = Image.new("RGB", (20, 10), "red")
    left_red.paste((0, 0, 255), (10, 0, 20, 10))
    colored = tmp_path / "color.png"
    left_red.save(colored)
    PillowImageConverter("png").convert(
        _ctx(
            colored,
            "png",
            flipped,
            "png",
            ImageExportOptions(flip="horizontal"),
        )
    )
    with Image.open(flipped) as result:
        assert result.getpixel((1, 5))[2] > 200


def test_custom_background_and_color_modes(tmp_path):
    source = tmp_path / "a.png"
    Image.new("RGBA", (10, 10), (255, 0, 0, 0)).save(source)

    jpg = tmp_path / "a.jpg"
    PillowImageConverter("jpg").convert(
        _ctx(source, "png", jpg, "jpg", ImageExportOptions(background="#0000ff"))
    )
    with Image.open(jpg) as result:
        assert result.mode == "RGB"
        assert result.getpixel((5, 5)) == pytest.approx((0, 0, 255), abs=2)

    gray = tmp_path / "gray.png"
    PillowImageConverter("png").convert(
        _ctx(source, "png", gray, "png", ImageExportOptions(color_mode="gray"))
    )
    with Image.open(gray) as result:
        assert result.mode == "L"

    indexed = tmp_path / "indexed.png"
    PillowImageConverter("png").convert(
        _ctx(source, "png", indexed, "png", ImageExportOptions(color_mode="indexed"))
    )
    with Image.open(indexed) as result:
        assert result.mode == "P"


def test_target_size_compression_and_subsampling(tmp_path):
    source = tmp_path / "noise.png"
    Image.effect_noise((300, 300), 100).convert("RGB").save(source)
    target = tmp_path / "small.jpg"

    PillowImageConverter("jpg").convert(
        _ctx(
            source,
            "png",
            target,
            "jpg",
            ImageExportOptions(quality=95, target_size_kb=10, chroma_subsampling="420"),
        )
    )
    assert target.stat().st_size <= 10 * 1024


def test_metadata_policies_keep_gps_or_strip_it(tmp_path):
    source = tmp_path / "photo.jpg"
    exif = Image.Exif()
    exif[0x0112] = 6
    exif[0x010F] = "TestCam"
    exif[34853] = {1: "N", 2: (2, 1), 3: "E", 4: (3, 1)}
    Image.new("RGB", (40, 20), "white").save(source, exif=exif)

    results = {}
    for policy in ("strip", "safe", "keep"):
        target = tmp_path / f"{policy}.jpg"
        PillowImageConverter("jpg").convert(
            _ctx(source, "jpg", target, "jpg", ImageExportOptions(metadata=policy))
        )
        with Image.open(target) as result:
            assert result.size == (20, 40)
            results[policy] = dict(result.getexif())

    assert results["strip"] == {}
    assert results["safe"].get(0x010F) == "TestCam"
    assert 34853 not in results["safe"]
    assert 0x0112 not in results["safe"]
    assert results["keep"].get(0x010F) == "TestCam"
    assert 34853 in results["keep"]
    assert 0x0112 not in results["keep"]


def test_image_export_options_validation():
    with pytest.raises(ValueError):
        ImageExportOptions(quality=0)
    with pytest.raises(ValueError):
        ImageExportOptions(rotate=45)
    with pytest.raises(ValueError):
        ImageExportOptions(background="purple")
    with pytest.raises(ValueError):
        ImageExportOptions(color_mode="cmyk")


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


def _gradient_image(size=(64, 48)):
    image = Image.new("RGB", size)
    pixels = image.load()
    for y in range(size[1]):
        for x in range(size[0]):
            pixels[x, y] = (x * 4 % 256, y * 5 % 256, (x + y) * 2 % 256)
    return image


def test_bilevel_and_tiff_compressions(tmp_path):
    source = tmp_path / "grad.png"
    _gradient_image().save(source)

    bilevel = tmp_path / "bilevel.png"
    PillowImageConverter("png").convert(
        _ctx(source, "png", bilevel, "png", ImageExportOptions(color_mode="bilevel"))
    )
    with Image.open(bilevel) as result:
        assert result.mode == "1"
        assert {value for _, value in result.getcolors() or []} <= {0, 255}

    for compression, expected in (
        ("none", "raw"),
        ("lzw", "tiff_lzw"),
        ("zip", "tiff_adobe_deflate"),
        ("g4", "group4"),
    ):
        target = tmp_path / f"{compression}.tiff"
        PillowImageConverter("tiff").convert(
            _ctx(
                source,
                "png",
                target,
                "tiff",
                ImageExportOptions(tiff_compression=compression, dither=False),
            )
        )
        with Image.open(target) as result:
            result.load()
            assert result.info.get("compression") == expected
            if compression == "g4":
                assert result.mode == "1"


def test_16bit_png_and_tiff_preserve_depth_and_samples(tmp_path):
    source = tmp_path / "grad.png"
    _gradient_image().save(source)

    png = tmp_path / "rgb16.png"
    PillowImageConverter("png").convert(
        _ctx(source, "png", png, "png", ImageExportOptions(bit_depth="16", color_mode="rgb"))
    )
    data = png.read_bytes()
    assert struct.unpack(">IIBBBBB", data[16:29])[2:] == (16, 2, 0, 0, 0)
    with Image.open(png) as result:
        assert result.getpixel((63, 47)) == (252, 235, 220)

    tiff = tmp_path / "rgb16.tiff"
    PillowImageConverter("tiff").convert(
        _ctx(
            source,
            "png",
            tiff,
            "tiff",
            ImageExportOptions(bit_depth="16", color_mode="rgb", tiff_compression="lzw"),
        )
    )
    with Image.open(tiff) as result:
        result.load()
        assert result.tag_v2.get(258) == (16, 16, 16)
        assert result.tag_v2.get(277) == 3
        assert result.getpixel((63, 47)) == (252, 235, 220)


def test_grayscale_16bit_source_roundtrip_and_downgrade(tmp_path):
    source = tmp_path / "gray16.png"
    pixels = [value * 17 for value in range(30)]
    raw = b"".join(struct.pack("<H", value) for value in pixels)
    Image.frombytes("I;16", (6, 5), raw).save(source)

    copied = tmp_path / "copy.png"
    PillowImageConverter("png").convert(_ctx(source, "png", copied, "png"))
    with Image.open(copied) as result:
        assert result.mode == "I;16"
        assert result.getpixel((1, 0)) == 17
        assert result.getpixel((5, 4)) == 493

    downgraded = tmp_path / "8bit.png"
    PillowImageConverter("png").convert(
        _ctx(source, "png", downgraded, "png", ImageExportOptions(bit_depth="8"))
    )
    with Image.open(downgraded) as result:
        assert result.mode == "L"


def test_indexed_palette_colors_and_dither(tmp_path):
    source = tmp_path / "grad.png"
    _gradient_image().save(source)
    outputs = {}
    for dither in (True, False):
        target = tmp_path / f"idx-{dither}.png"
        PillowImageConverter("png").convert(
            _ctx(
                source,
                "png",
                target,
                "png",
                ImageExportOptions(color_mode="indexed", palette_colors=8, dither=dither),
            )
        )
        with Image.open(target) as result:
            assert result.mode == "P"
            assert len(result.getcolors() or []) <= 8
            assert len(result.getpalette() or []) // 3 <= 8
            outputs[dither] = target.read_bytes()
    assert outputs[True] != outputs[False]


def test_multipage_tiff_and_first_frame(tmp_path):
    source = tmp_path / "multi.tiff"
    first = Image.new("RGB", (10, 10), "red")
    second = Image.new("RGB", (10, 10), "blue")
    first.save(source, format="TIFF", save_all=True, append_images=[second])

    target = tmp_path / "out.tiff"
    extension = PillowImageConverter("tiff").convert(_ctx(source, "tiff", target, "tiff"))
    assert extension is None
    with Image.open(target) as result:
        assert result.n_frames == 2
        result.seek(0)
        assert result.convert("RGB").getpixel((0, 0)) == (255, 0, 0)
        result.seek(1)
        assert result.convert("RGB").getpixel((0, 0)) == (0, 0, 255)

    single = tmp_path / "first.tiff"
    PillowImageConverter("tiff").convert(
        _ctx(source, "tiff", single, "tiff", ImageExportOptions(frames="first"))
    )
    with Image.open(single) as result:
        assert result.n_frames == 1
        assert result.getpixel((0, 0)) == (255, 0, 0)

    deep = tmp_path / "deep16.tiff"
    PillowImageConverter("tiff").convert(
        _ctx(
            source,
            "tiff",
            deep,
            "tiff",
            ImageExportOptions(bit_depth="16", color_mode="rgb", tiff_compression="lzw"),
        )
    )
    with Image.open(deep) as result:
        assert result.n_frames == 2
        assert result.tag_v2.get(258) == (16, 16, 16)
        result.seek(1)
        assert result.convert("RGB").getpixel((0, 0)) == (0, 0, 255)


def test_animated_gif_preserved_or_first_frame(tmp_path):
    frames = [Image.new("RGB", (16, 16), "red"), Image.new("RGB", (16, 16), "blue")]
    source = tmp_path / "anim.gif"
    frames[0].save(
        source,
        save_all=True,
        append_images=frames[1:],
        duration=[100, 300],
        loop=0,
    )

    target = tmp_path / "out.gif"
    PillowImageConverter("gif").convert(_ctx(source, "gif", target, "gif"))
    with Image.open(target) as result:
        assert result.n_frames == 2
        durations = []
        for index in range(result.n_frames):
            result.seek(index)
            durations.append(result.info.get("duration"))
        assert durations == [100, 300]

    first = tmp_path / "first.gif"
    PillowImageConverter("gif").convert(
        _ctx(source, "gif", first, "gif", ImageExportOptions(frames="first"))
    )
    with Image.open(first) as result:
        assert getattr(result, "n_frames", 1) == 1


def test_animated_gif_to_webp(tmp_path):
    from PIL import features

    if not features.check("webp"):
        pytest.skip("当前 Pillow 未编译 WebP 支持")
    frames = [Image.new("RGB", (16, 16), "red"), Image.new("RGB", (16, 16), "blue")]
    source = tmp_path / "anim.gif"
    frames[0].save(source, save_all=True, append_images=frames[1:], duration=[100, 300], loop=0)
    target = tmp_path / "out.webp"
    PillowImageConverter("webp").convert(_ctx(source, "gif", target, "webp"))
    with Image.open(target) as result:
        assert result.format == "WEBP"
        assert result.n_frames == 2


def test_ico_multi_size(tmp_path):
    source = tmp_path / "app.png"
    Image.new("RGBA", (300, 300), (255, 0, 0, 255)).save(source)

    target = tmp_path / "multi.ico"
    PillowImageConverter("ico").convert(
        _ctx(source, "png", target, "ico", ImageExportOptions(ico_multi_size=True))
    )
    with Image.open(target) as result:
        assert {
            (16, 16),
            (32, 32),
            (48, 48),
            (64, 64),
            (128, 128),
            (256, 256),
        } <= result.ico.sizes()


@pytest.mark.parametrize("side", [1, 8, 15])
def test_ico_multi_size_keeps_small_image_at_original_size(tmp_path, side):
    source = tmp_path / f"small_{side}.png"
    Image.new("RGBA", (side, side), (255, 0, 0, 255)).save(source)

    target = tmp_path / f"small_{side}.ico"
    PillowImageConverter("ico").convert(
        _ctx(source, "png", target, "ico", ImageExportOptions(ico_multi_size=True))
    )
    with Image.open(target) as result:
        assert result.ico.sizes() == {(side, side)}


def test_icc_color_management_and_metadata_modes(tmp_path):
    source = tmp_path / "red.jpg"
    Image.new("RGB", (16, 16), (255, 0, 0)).save(source, quality=100)

    p3 = tmp_path / "p3.png"
    PillowImageConverter("png").convert(
        _ctx(source, "jpg", p3, "png", ImageExportOptions(icc="display_p3"))
    )
    with Image.open(p3) as result:
        assert result.getpixel((0, 0)) == pytest.approx((233, 51, 35), abs=3)
        assert len(result.info.get("icc_profile") or b"") > 1000

    adobe = tmp_path / "adobe.png"
    PillowImageConverter("png").convert(
        _ctx(source, "jpg", adobe, "png", ImageExportOptions(icc="adobe_rgb"))
    )
    with Image.open(adobe) as result:
        assert result.getpixel((0, 0)) == pytest.approx((219, 0, 0), abs=3)
        assert len(result.info.get("icc_profile") or b"") > 100

    kept = tmp_path / "keep.png"
    PillowImageConverter("png").convert(
        _ctx(p3, "png", kept, "png", ImageExportOptions(icc="keep"))
    )
    with Image.open(kept) as result:
        assert result.info.get("icc_profile") == Image.open(p3).info.get("icc_profile")

    stripped = tmp_path / "strip.png"
    PillowImageConverter("png").convert(
        _ctx(p3, "png", stripped, "png", ImageExportOptions(icc="strip"))
    )
    with Image.open(stripped) as result:
        assert not result.info.get("icc_profile")

    back = tmp_path / "back-srgb.png"
    PillowImageConverter("png").convert(
        _ctx(p3, "png", back, "png", ImageExportOptions(icc="srgb"))
    )
    with Image.open(back) as result:
        # 必须按源文件内嵌的 Display P3 配置转换回 sRGB，而不是假设源是 sRGB。
        assert result.getpixel((0, 0)) == pytest.approx((255, 0, 0), abs=3)

    rgba_source = tmp_path / "rgba.png"
    Image.new("RGBA", (8, 8), (255, 0, 0, 128)).save(rgba_source)
    rgba_out = tmp_path / "rgba-p3.png"
    PillowImageConverter("png").convert(
        _ctx(
            rgba_source,
            "png",
            rgba_out,
            "png",
            ImageExportOptions(icc="display_p3", color_mode="rgba"),
        )
    )
    with Image.open(rgba_out) as result:
        assert result.mode == "RGBA"
        assert result.getpixel((0, 0)) == pytest.approx((234, 51, 35, 128), abs=3)


def test_p1_export_options_validation():
    for kwargs in (
        {"bit_depth": "12"},
        {"palette_colors": 1},
        {"palette_colors": 257},
        {"dither": "yes"},
        {"tiff_compression": "brotli"},
        {"frames": "middle"},
        {"ico_multi_size": "yes"},
        {"icc": "prophoto"},
        {"bit_depth": "16", "color_mode": "bilevel"},
    ):
        with pytest.raises(ValueError):
            ImageExportOptions(**kwargs)


def _make_psd(path, width=8, height=4, rgba=(255, 0, 0, 128)):
    red, green, blue, alpha = rgba
    planes = [
        bytes([red]) * (width * height),
        bytes([green]) * (width * height),
        bytes([blue]) * (width * height),
        bytes([alpha]) * (width * height),
    ]
    data = b"8BPS" + struct.pack(">H", 1) + b"\x00" * 6
    data += struct.pack(">HIIHH", 4, height, width, 8, 3)
    data += struct.pack(">I", 0) * 3 + struct.pack(">H", 0) + b"".join(planes)
    path.write_bytes(data)


def test_p2_avif_heic_and_psd_conversions_are_registered():
    from convert_tool.infrastructure.converters.factory import build_converter_registry

    registry = build_converter_registry()
    keys = {item.key for item in registry.capabilities()}
    formats = ("png", "jpg", "bmp", "tiff", "webp", "gif", "ico", "avif", "heic")
    for source in formats:
        for target in formats:
            if source != target:
                assert ConversionKey(FileFormat(source), FileFormat(target)) in keys
    for target in (*formats, "pdf"):
        assert ConversionKey(FileFormat("psd"), FileFormat(target)) in keys
    assert ConversionKey(FileFormat("avif"), FileFormat("pdf")) in keys
    assert ConversionKey(FileFormat("heic"), FileFormat("pdf")) in keys


def test_avif_and_heic_encode_alpha_icc_and_metadata(tmp_path):
    source = tmp_path / "rgba.png"
    exif = Image.Exif()
    exif[0x010F] = "P2Cam"
    Image.new("RGBA", (24, 16), (200, 30, 40, 120)).save(source, exif=exif)
    for target in ("avif", "heic"):
        output = tmp_path / f"out.{target}"
        PillowImageConverter(target).convert(
            _ctx(
                source,
                "png",
                output,
                target,
                ImageExportOptions(quality=60, icc="display_p3", metadata="keep"),
            )
        )
        with Image.open(output) as result:
            assert result.format == ("AVIF" if target == "avif" else "HEIF")
            assert result.size == (24, 16)
            assert result.mode == "RGBA"
            assert result.getpixel((0, 0)) == pytest.approx((184, 50, 48, 120), abs=3)
            assert len(result.info.get("icc_profile") or b"") > 1000
            assert result.info.get("exif")


def test_avif_and_heic_animation_and_first_frame(tmp_path):
    first = Image.new("RGB", (16, 16), (255, 0, 0))
    second = Image.new("RGB", (16, 16), (0, 255, 0))
    source = tmp_path / "anim.gif"
    first.save(source, save_all=True, append_images=[second], duration=[100, 300], loop=0)

    for target in ("avif", "heic"):
        output = tmp_path / f"anim.{target}"
        PillowImageConverter(target).convert(
            _ctx(source, "gif", output, target, ImageExportOptions(quality=60))
        )
        with Image.open(output) as result:
            assert getattr(result, "n_frames", 1) == 2
            assert result.size == (16, 16)
        single = tmp_path / f"single.{target}"
        PillowImageConverter(target).convert(
            _ctx(
                source,
                "gif",
                single,
                target,
                ImageExportOptions(quality=60, frames="first"),
            )
        )
        with Image.open(single) as result:
            assert getattr(result, "n_frames", 1) == 1


def test_avif_and_heic_target_size_compression(tmp_path):
    source = tmp_path / "noise.png"
    pixels = bytes((index * 37) % 256 for index in range(96 * 96 * 3))
    Image.frombytes("RGB", (96, 96), pixels).save(source)
    for target in ("avif", "heic"):
        output = tmp_path / f"small.{target}"
        PillowImageConverter(target).convert(
            _ctx(
                source,
                "png",
                output,
                target,
                ImageExportOptions(target_size_kb=20, quality=90),
            )
        )
        assert output.stat().st_size <= 20 * 1024


def test_psd_merged_image_exports_rgba_and_pdf(tmp_path):
    source = tmp_path / "layered.psd"
    _make_psd(source)
    png = tmp_path / "from-psd.png"
    PillowImageConverter("png").convert(_ctx(source, "psd", png, "png"))
    with Image.open(png) as result:
        assert result.size == (8, 4)
        assert result.mode == "RGBA"
        assert result.getpixel((0, 0)) == (255, 0, 0, 128)

    heic = tmp_path / "from-psd.heic"
    PillowImageConverter("heic").convert(_ctx(source, "psd", heic, "heic"))
    with Image.open(heic) as result:
        assert result.size == (8, 4)

    pdf = tmp_path / "from-psd.pdf"
    ImageToPdfConverter().convert(_ctx(source, "psd", pdf, "pdf"))
    document = pymupdf.open(pdf)
    try:
        assert document.page_count == 1
        images = document[0].get_images(full=True)
        assert document.extract_image(images[0][0])["ext"] == "png"
    finally:
        document.close()


def test_p2_raw_conversions_are_registered_and_aliases_normalize():
    from convert_tool.infrastructure.converters.factory import build_converter_registry

    registry = build_converter_registry()
    keys = {item.key for item in registry.capabilities()}
    targets = ("png", "jpg", "bmp", "tiff", "webp", "gif", "ico", "avif", "heic", "pdf")
    for target in targets:
        assert ConversionKey(FileFormat("raw"), FileFormat(target)) in keys
    for alias in ("cr2", "cr3", "nef", "arw", "dng", "orf", "rw2", "raf", "pef", "srw", "x3f"):
        assert FileFormat(alias) == FileFormat("raw")


def test_raw_missing_dependency_reports_install_hint(tmp_path, monkeypatch):
    import sys

    from convert_tool.domain.exceptions import ConversionError
    from convert_tool.infrastructure.image_support import open_image

    source = tmp_path / "fake.cr2"
    source.write_bytes(b"not a real raw")
    monkeypatch.setitem(sys.modules, "rawpy", None)
    with pytest.raises(ConversionError, match="rawpy"):
        open_image(source)


def test_raw_sample_exports_png_bit_exact_and_other_targets(tmp_path):
    rawpy = pytest.importorskip("rawpy")
    sample = Path(__file__).resolve().parents[1] / "tests/测试文件/raw_samples/kodak_dc50.kdc"
    if not sample.is_file():
        pytest.skip("缺少本地公开 RAW 样本 kodak_dc50.kdc")

    with rawpy.imread(str(sample)) as raw:
        expected = raw.postprocess(
            use_camera_wb=True,
            output_color=rawpy.ColorSpace.sRGB,
            output_bps=8,
            half_size=False,
        )
    height, width = expected.shape[:2]

    png = tmp_path / "raw.png"
    PillowImageConverter("png").convert(_ctx(sample, "kdc", png, "png"))
    with Image.open(png) as result:
        assert result.size == (width, height)
        assert result.mode == "RGB"
        assert result.tobytes() == expected.tobytes()

    for target in ("jpg", "tiff", "avif", "heic"):
        output = tmp_path / f"raw.{target}"
        PillowImageConverter(target).convert(_ctx(sample, "kdc", output, target))
        with Image.open(output) as result:
            assert result.size == (width, height)
            assert result.convert("RGB").getbbox() is not None

    pdf = tmp_path / "raw.pdf"
    ImageToPdfConverter().convert(_ctx(sample, "kdc", pdf, "pdf"))
    document = pymupdf.open(pdf)
    try:
        assert document.page_count == 1
        assert document[0].get_images()
    finally:
        document.close()
