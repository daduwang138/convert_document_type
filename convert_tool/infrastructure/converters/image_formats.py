"""图片格式与像素格式转换（Pillow）。

覆盖 GIF / ICO 在内的常见栅格格式互转，并支持普通模式与高级像素格式面板：
- 文件层：JPG / PNG / BMP / TIFF / WebP / GIF / ICO 任意方向；
- 像素层：RGB / RGBA / 灰度 / 索引色 / 二值，位深（8/16-bit）、调色板颜色数与抖动、
  Alpha 增删/拍平、TIFF 压缩（none/LZW/ZIP/CCITT G4）、JPEG 色度采样；
- 容器层：多页 TIFF、ICO 多尺寸、GIF/WebP 动图保留或首帧，其他多帧目标保持 ZIP；
- 输出层：质量/目标体积、尺寸与 DPI、旋转翻转、EXIF 方向摆正、元数据与 ICC 策略。

几个真实坑：
- PNG 带透明底转 JPG/BMP 会变黑：按背景色合成后再转（默认白底）；
- 手机照片带 EXIF 方向：先 `exif_transpose` 再转，否则横竖颠倒；
- 保留 EXIF 时方向标签必须删掉（像素已摆正，否则查看器二次旋转）；
- Pillow 不能写 16-bit RGB/RGBA PNG/TIFF，由 `image_pixel_codecs` 直接写容器；
- ICC 转换只能在确定输出为 RGB/RGBA 时进行，灰度/索引色/二值输出不嵌入 RGB profile。
"""

from __future__ import annotations

import io
import logging
import zipfile
from pathlib import Path
from typing import Any

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import ImageExportOptions

from ..image_support import open_image
from .contracts import MAX_IMAGE_FRAMES, ConversionContext
from .icc_profiles import ICC_PROFILES
from .image_pixel_codecs import encode_png16, encode_tiff16, encode_tiff16_pages
from .input_guard import guard_image

logger = logging.getLogger(__name__)

IMAGE_TARGETS = ("png", "jpg", "bmp", "tiff", "webp", "gif", "ico", "avif", "heic")
LOSSLESS_TARGETS = ("png", "bmp", "tiff", "ico")
DEFAULT_QUALITY = 90

_ALPHA_TARGETS = frozenset({"png", "webp", "tiff", "gif", "ico", "avif", "heic"})
_EXIF_TARGETS = frozenset({"jpg", "png", "webp", "tiff", "avif", "heic"})
_DPI_TARGETS = frozenset({"jpg", "png", "webp", "tiff", "bmp"})
_ICC_TARGETS = frozenset({"jpg", "png", "webp", "tiff", "avif", "heic"})
_SUBSAMPLING = {"444": 0, "422": 1, "420": 2}
_AVIF_SUBSAMPLING = {"444": "4:4:4", "422": "4:2:2", "420": "4:2:0"}
_SHARP_TARGETS = ("jpg", "webp", "avif", "heic")
_TIFF_COMPRESSION = {
    "none": "raw",
    "lzw": "tiff_lzw",
    "zip": "tiff_adobe_deflate",
    "g4": "group4",
}
_SIXTEEN_MODES = ("I;16", "I;16L", "I;16B", "I;16N")
_ICO_SIZES = (16, 32, 48, 64, 128, 256)


def _parse_color(background: str) -> tuple[int, int, int]:
    if background in ("white", "keep"):
        return (255, 255, 255)
    if background == "black":
        return (0, 0, 0)
    text = background.strip()
    if len(text) == 7 and text.startswith("#"):
        try:
            return (int(text[1:3], 16), int(text[3:5], 16), int(text[5:7], 16))
        except ValueError:
            pass
    raise ConversionError(f"无效的背景色: {background!r}")


def _has_alpha(image) -> bool:
    return image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info)


def _flatten(image, color: tuple[int, int, int]):
    """把透明通道合成到指定底色，返回 RGB（非透明图直接转 RGB）。"""
    from PIL import Image

    if not _has_alpha(image):
        return image.convert("RGB")
    rgba = image.convert("RGBA")
    background = Image.new("RGB", rgba.size, color)
    background.paste(rgba, mask=rgba.split()[-1])
    return background


def _dither_mode(options: ImageExportOptions):
    from PIL import Image

    return Image.Dither.FLOYDSTEINBERG if options.dither else Image.Dither.NONE


def _exif_bytes(image, policy: str) -> bytes | None:
    """按策略生成要写入的 EXIF：strip 清空；safe 去掉 GPS；keep 保留其余。

    方向标签（0x0112）始终删除——像素已经按方向摆正，再保留会让查看器二次旋转。
    """
    if policy == "strip":
        return None
    try:
        source = image.getexif()
        if not source:
            return None
        # 直接改加载出来的 Exif 对象再序列化，才能保留 GPS 等嵌套 IFD；
        # 重新构造 Image.Exif 会丢失文件指针，序列化嵌套 IFD 时会失败。
        if 0x0112 in source:
            del source[0x0112]
        if policy == "safe" and 0x8825 in source:
            del source[0x8825]
        return source.tobytes()
    except Exception as error:
        logger.debug("EXIF 读取/序列化失败，已跳过元数据: %s", error)
        return None


def _transform(image, options: ImageExportOptions):
    from PIL import Image

    rotation = {
        90: Image.Transpose.ROTATE_270,
        180: Image.Transpose.ROTATE_180,
        270: Image.Transpose.ROTATE_90,
    }
    if options.rotate in rotation:
        image = image.transpose(rotation[options.rotate])
    if options.flip == "horizontal":
        image = image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    elif options.flip == "vertical":
        image = image.transpose(Image.Transpose.FLIP_TOP_BOTTOM)
    if options.width is None and options.height is None:
        return image
    width, height = image.size
    if options.width and options.height:
        scale = min(options.width / width, options.height / height)
    elif options.width:
        scale = options.width / width
    else:
        scale = options.height / height
    if abs(scale - 1.0) < 1e-9:
        return image
    size = (max(1, round(width * scale)), max(1, round(height * scale)))
    return image.resize(size, Image.Resampling.LANCZOS)


def _quantize(image, colors: int = 256, options: ImageExportOptions | None = None):
    """索引色转换：中位切分量化，再按抖动开关映射到生成的调色板。"""
    from PIL import Image

    rgb = image.convert("RGB")
    count = max(1, min(256, colors))
    palette = rgb.quantize(colors=count, method=Image.Quantize.MEDIANCUT)
    dither = _dither_mode(options) if options is not None else Image.Dither.FLOYDSTEINBERG
    # Image.quantize(colors=...) 自身不执行抖动；必须对已有调色板再量一次。
    return rgb.quantize(palette=palette, dither=dither)


def _quantize_with_transparency(
    image, colors: int = 256, options: ImageExportOptions | None = None
):
    """索引色且保留透明：留 1 个透明索引，二值化 Alpha。"""
    rgba = image.convert("RGBA")
    alpha = rgba.getchannel("A")
    mask = alpha.point(lambda value: 255 if value < 128 else 0)
    opaque_colors = max(1, colors - 1)
    indexed = _quantize(rgba, colors=opaque_colors, options=options)
    palette = list(indexed.getpalette() or [])
    transparent_index = max(1, min(255, colors - 1))
    needed = (transparent_index + 1) * 3
    if len(palette) < needed:
        palette.extend([0] * (needed - len(palette)))
    indexed.putpalette(palette[: max(768, needed)])
    indexed.paste(transparent_index, mask=mask)
    indexed.info["transparency"] = transparent_index
    return indexed


def _prepare_pixels(image, target: str, options: ImageExportOptions):
    """按目标格式与像素格式选项处理颜色模型、背景和 Alpha。"""
    keep_alpha = options.background == "keep" and target in _ALPHA_TARGETS
    color = _parse_color(options.background)

    if options.color_mode == "bilevel":
        return _flatten(image, color).convert("1", dither=_dither_mode(options))

    if options.color_mode == "indexed":
        if keep_alpha and _has_alpha(image):
            return _quantize_with_transparency(image, options.palette_colors, options)
        return _quantize(_flatten(image, color), options.palette_colors, options)

    if options.color_mode == "gray":
        if (
            image.mode in _SIXTEEN_MODES
            and options.bit_depth in ("auto", "16")
            and target in ("png", "tiff")
        ):
            return image
        return _flatten(image, color).convert("L")

    if options.color_mode == "rgb":
        return _flatten(image, color)

    if options.color_mode == "rgba":
        if keep_alpha:
            return image.convert("RGBA")
        return _flatten(image, color)

    # auto：不支持透明的目标必须拍平；支持透明的目标保留原有模式。
    if image.mode in _SIXTEEN_MODES:
        if options.bit_depth == "8" or target not in ("png", "tiff"):
            return image.convert("L")
        return image
    if not keep_alpha and _has_alpha(image):
        return _flatten(image, color)
    if image.mode == "P":
        if target in ("gif", "png", "tiff", "ico"):
            return image
        return image.convert("RGBA" if "transparency" in image.info else "RGB")
    if image.mode == "LA" and target in ("png", "webp", "tiff"):
        return image
    if image.mode not in ("1", "L", "P", "RGB", "RGBA", "LA", "I", "F") + _SIXTEEN_MODES:
        return image.convert("RGB")
    return image


def _prepare_for_target(image, target: str, options: ImageExportOptions):
    from PIL import Image

    prepared = _prepare_pixels(image, target, options)
    color = _parse_color(options.background)
    if target == "tiff" and options.tiff_compression == "g4":
        # CCITT Group 4 只接受 1-bit 二值页，自动二值化。
        prepared = _flatten(prepared, color).convert("1", dither=_dither_mode(options))
    if target == "jpg":
        if prepared.mode not in ("L", "RGB", "CMYK"):
            prepared = _flatten(prepared, color)
        return prepared
    if target == "bmp":
        if prepared.mode in _SIXTEEN_MODES:
            prepared = prepared.convert("L")
        if prepared.mode not in ("1", "L", "P", "RGB"):
            prepared = _flatten(prepared, color)
        return prepared
    if target in ("webp", "avif", "heic"):
        if prepared.mode == "P":
            prepared = prepared.convert("RGBA" if "transparency" in prepared.info else "RGB")
        elif prepared.mode == "LA":
            prepared = prepared.convert("RGBA")
        elif prepared.mode in _SIXTEEN_MODES or prepared.mode == "I":
            prepared = prepared.convert("L").convert("RGB")
        elif prepared.mode == "1":
            prepared = prepared.convert("L")
        elif prepared.mode not in ("L", "RGB", "RGBA"):
            prepared = prepared.convert("RGB")
        return prepared
    if target == "png":
        if prepared.mode == "P" and options.color_mode != "indexed":
            return prepared.convert("RGBA")
        return prepared
    if target == "tiff":
        if prepared.mode == "P" and options.color_mode != "indexed":
            return prepared.convert("RGBA")
        return prepared
    if target == "gif":
        if prepared.mode == "P":
            return prepared
        if (
            _has_alpha(prepared)
            and options.background == "keep"
            and options.color_mode in ("auto", "rgba")
        ):
            return _quantize_with_transparency(prepared, options.palette_colors, options)
        return _quantize(_flatten(prepared, color), options.palette_colors, options)
    if target == "ico":
        if prepared.mode in _SIXTEEN_MODES:
            prepared = prepared.convert("L")
        if prepared.mode not in ("RGB", "RGBA"):
            prepared = prepared.convert("RGBA" if _has_alpha(prepared) else "RGB")
        if max(prepared.size) > 256:
            prepared.thumbnail((256, 256), Image.Resampling.LANCZOS)
        return prepared
    return prepared


def _apply_icc(image, mode: str, source_icc: bytes | None, target: str):
    """返回 (处理后图像, 要写入目标的 ICC 字节)。"""
    if target not in _ICC_TARGETS or image.mode not in ("RGB", "RGBA"):
        return image, None
    if mode == "strip":
        return image, None
    if mode == "keep":
        if source_icc and len(source_icc) > 128:
            return image, bytes(source_icc)
        return image, None
    target_bytes = ICC_PROFILES.get(mode)
    if target_bytes is None:
        return image, None
    try:
        from PIL import ImageCms

        source_profile: Any
        if source_icc and len(source_icc) > 128:
            source_profile = ImageCms.ImageCmsProfile(io.BytesIO(bytes(source_icc)))
        else:
            source_profile = ImageCms.createProfile("sRGB")
        destination = ImageCms.ImageCmsProfile(io.BytesIO(target_bytes))
        transform = ImageCms.buildTransform(
            source_profile,
            destination,
            "RGB",
            "RGB",
            renderingIntent=ImageCms.Intent.RELATIVE_COLORIMETRIC,
        )
        if image.mode == "RGBA":
            alpha = image.getchannel("A")
            converted = ImageCms.applyTransform(image.convert("RGB"), transform)
            if converted is None:
                return image, None
            converted.putalpha(alpha)
            return converted, target_bytes
        converted = ImageCms.applyTransform(image, transform)
        if converted is None:
            return image, None
        return converted, target_bytes
    except Exception as error:
        logger.debug("ICC 转换失败，保留原图: %s", error)
        return image, None


def _should_use_16bit(image, target: str, options: ImageExportOptions) -> bool:
    if target not in ("png", "tiff"):
        return False
    if target == "tiff" and options.tiff_compression == "g4":
        return False
    return options.bit_depth == "16" or (
        options.bit_depth == "auto" and image.mode in _SIXTEEN_MODES
    )


def _as_i16_from_l(image):
    """把 8-bit 灰度按 v*257 提升成 I;16。"""
    from PIL import Image

    raw = image.convert("L").tobytes()
    doubled = bytearray(len(raw) * 2)
    doubled[0::2] = raw
    doubled[1::2] = raw
    return Image.frombytes("I;16", image.size, bytes(doubled))


class PillowImageConverter:
    def __init__(self, target: str, quality: int = DEFAULT_QUALITY) -> None:
        self._target = target
        self._quality = quality

    @guard_image
    def convert(self, context: ConversionContext) -> str | None:
        from PIL import ImageOps, ImageSequence

        options = context.image_options or ImageExportOptions(quality=self._quality)
        with open_image(context.source_path) as image:
            source_format = (getattr(image, "format", "") or "").upper()
            raw_frames = []
            durations = []
            if source_format == "PSD":
                # PSD 只导出合并后的合成图；不能遍历图层（ImageSequence 会 seek 到图层）。
                frame_count = 1
                durations.append(100)
                raw_frames.append(ImageOps.exif_transpose(image))
            else:
                frame_count = getattr(image, "n_frames", 1)
                if frame_count > MAX_IMAGE_FRAMES:
                    raise ConversionError(
                        f"图片包含 {frame_count} 帧，超过单次转换上限 {MAX_IMAGE_FRAMES} 帧"
                    )
                for frame in ImageSequence.Iterator(image):
                    duration = frame.info.get("duration", image.info.get("duration", 100))
                    durations.append(duration or 100)
                    raw_frames.append(ImageOps.exif_transpose(frame))
            dpi = options.dpi if options.dpi is not None else image.info.get("dpi")
            source_icc = image.info.get("icc_profile")
            loop = image.info.get("loop", 0)
            exif = _exif_bytes(image, options.metadata)

        if not raw_frames:
            raise ConversionError("图片中没有可转换的帧")
        if options.frames == "first":
            raw_frames = raw_frames[:1]
            durations = durations[:1]
        frames = [_transform(frame, options) for frame in raw_frames]
        prepared = []
        for frame in frames:
            target_image = _prepare_for_target(frame, self._target, options)
            target_image, icc = _apply_icc(
                target_image,
                options.icc,
                bytes(source_icc) if source_icc else None,
                self._target,
            )
            # Pillow 保存 PNG/JPEG 时会回退读取 image.info，这里必须清掉源 profile，
            # 否则 strip 策略仍会把源 ICC 原样写进输出。
            target_image.info.pop("icc_profile", None)
            prepared.append((target_image, icc))

        if len(prepared) == 1:
            image, icc = prepared[0]
            self._save_prepared(image, icc, context.target_path, options, dpi, exif)
            return None

        if self._target == "tiff" and self._save_multipage_tiff(
            prepared, context.target_path, options, dpi, exif
        ):
            return None
        if self._target in ("gif", "webp", "avif", "heic") and self._save_animation(
            prepared, durations, loop, context.target_path, options, dpi, exif
        ):
            return None

        with zipfile.ZipFile(context.target_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for index, (image, icc) in enumerate(prepared, start=1):
                buffer = io.BytesIO()
                self._save_prepared(image, icc, buffer, options, dpi, exif)
                archive.writestr(f"image_{index:03d}.{self._target}", buffer.getvalue())
        return ".zip"

    def _save_prepared(self, image, icc, destination, options, dpi, exif) -> None:
        target = self._target
        if _should_use_16bit(image, target, options):
            if target == "png":
                data = encode_png16(image, dpi=dpi, exif=exif, icc=icc)
            elif image.mode in ("RGB", "RGBA"):
                data = encode_tiff16(
                    image,
                    compression=options.tiff_compression,
                    dpi=dpi,
                    icc=icc,
                )
            else:
                source = image if image.mode in _SIXTEEN_MODES else _as_i16_from_l(image)
                data = self._encode_grayscale16_tiff(source, options, dpi, exif, icc)
            self._write(destination, data)
            return
        if target in _SHARP_TARGETS and options.target_size_kb is not None:
            data = self._encode_with_limit(image, options, dpi, exif, icc)
        else:
            data = self._encode(image, options.quality, options, dpi, exif, icc)
        self._write(destination, data)

    @staticmethod
    def _write(destination: Path | io.BytesIO, data: bytes) -> None:
        if isinstance(destination, Path):
            destination.write_bytes(data)
        else:
            destination.write(data)

    def _encode_grayscale16_tiff(self, image, options, dpi, exif, icc) -> bytes:
        extra: dict[str, object] = {}
        if dpi:
            extra["dpi"] = (dpi, dpi) if isinstance(dpi, (int, float)) else dpi
        if exif:
            extra["exif"] = exif
        if icc:
            extra["icc_profile"] = icc
        buffer = io.BytesIO()
        image.save(
            buffer,
            format="TIFF",
            compression=_TIFF_COMPRESSION[options.tiff_compression],
            **extra,
        )
        return buffer.getvalue()

    def _save_multipage_tiff(self, prepared, destination, options, dpi, exif) -> bool:
        frames = [image for image, _ in prepared]
        icc = prepared[0][1]
        uses_16bit = any(_should_use_16bit(image, "tiff", options) for image in frames)
        if uses_16bit and all(image.mode in ("RGB", "RGBA") for image in frames):
            data = encode_tiff16_pages(
                frames,
                compression=options.tiff_compression,
                dpi=dpi,
                icc=icc,
            )
            self._write(destination, data)
            return True
        if uses_16bit and any(image.mode in ("RGB", "RGBA") for image in frames):
            # 混合颜色模式页暂走多帧 ZIP，避免把彩色页静默降成灰度。
            return False
        if uses_16bit:
            frames = [
                image if image.mode in _SIXTEEN_MODES else _as_i16_from_l(image) for image in frames
            ]
        extra: dict[str, object] = {
            "compression": _TIFF_COMPRESSION[options.tiff_compression],
            "save_all": True,
            "append_images": frames[1:],
        }
        if dpi:
            extra["dpi"] = (dpi, dpi) if isinstance(dpi, (int, float)) else dpi
        if exif:
            extra["exif"] = exif
        if icc:
            extra["icc_profile"] = icc
        buffer = io.BytesIO()
        frames[0].save(buffer, format="TIFF", **extra)
        self._write(destination, buffer.getvalue())
        return True

    def _save_animation(self, prepared, durations, loop, destination, options, dpi, exif) -> bool:
        frames = [image for image, _ in prepared]
        icc = prepared[0][1]
        extra: dict[str, object] = {
            "save_all": True,
            "append_images": frames[1:],
            "duration": durations,
            "loop": loop,
        }
        if self._target == "gif":
            extra["disposal"] = 2
            buffer = io.BytesIO()
            frames[0].save(buffer, format="GIF", **extra)
            self._write(destination, buffer.getvalue())
            return True
        if self._target == "webp":
            extra["quality"] = options.quality
            extra["method"] = 4
            if dpi:
                extra["dpi"] = (dpi, dpi) if isinstance(dpi, (int, float)) else dpi
            if icc:
                extra["icc_profile"] = icc
            buffer = io.BytesIO()
            frames[0].save(buffer, format="WEBP", **extra)
            self._write(destination, buffer.getvalue())
            return True
        if self._target == "avif":
            if icc:
                extra["icc_profile"] = icc
            if exif:
                extra["exif"] = exif
            if options.chroma_subsampling in _AVIF_SUBSAMPLING:
                extra["subsampling"] = _AVIF_SUBSAMPLING[options.chroma_subsampling]
            extra["quality"] = options.quality
            buffer = io.BytesIO()
            frames[0].save(buffer, format="AVIF", **extra)
            self._write(destination, buffer.getvalue())
            return True
        if self._target == "heic":
            if icc:
                extra["icc_profile"] = icc
            if exif:
                extra["exif"] = exif
            extra["quality"] = options.quality
            buffer = io.BytesIO()
            frames[0].save(buffer, format="HEIF", **extra)
            self._write(destination, buffer.getvalue())
            return True
        return False

    def _encode_with_limit(self, frame, options, dpi, exif, icc) -> bytes:
        """在质量范围内二分，找不超过目标体积的最高质量；最低质量仍超限则用最低档。"""
        limit = int(options.target_size_kb or 0) * 1024
        ceiling = max(1, min(100, options.quality))
        floor = 1
        best: bytes | None = None
        while floor <= ceiling:
            mid = (floor + ceiling) // 2
            data = self._encode(frame, mid, options, dpi, exif, icc)
            if len(data) <= limit:
                best = data
                floor = mid + 1
            else:
                ceiling = mid - 1
        if best is not None:
            return best
        return self._encode(frame, 1, options, dpi, exif, icc)

    def _encode(self, image, quality: int, options, dpi, exif, icc=None) -> bytes:
        target = self._target
        extra: dict[str, object] = {}
        if dpi and target in _DPI_TARGETS:
            extra["dpi"] = (dpi, dpi) if isinstance(dpi, (int, float)) else dpi
        if exif and target in _EXIF_TARGETS:
            extra["exif"] = exif
        if icc and target in _ICC_TARGETS:
            extra["icc_profile"] = icc
        buffer = io.BytesIO()
        if target == "jpg":
            if options.chroma_subsampling in _SUBSAMPLING:
                extra["subsampling"] = _SUBSAMPLING[options.chroma_subsampling]
            image.save(
                buffer,
                format="JPEG",
                quality=quality,
                optimize=True,
                progressive=True,
                **extra,
            )
        elif target == "webp":
            image.save(buffer, format="WEBP", quality=quality, method=4, **extra)
        elif target == "avif":
            if options.chroma_subsampling in _AVIF_SUBSAMPLING:
                extra["subsampling"] = _AVIF_SUBSAMPLING[options.chroma_subsampling]
            image.save(buffer, format="AVIF", quality=quality, speed=6, **extra)
        elif target == "heic":
            image.save(buffer, format="HEIF", quality=quality, **extra)
        elif target == "bmp":
            image.save(buffer, format="BMP", **extra)
        elif target == "tiff":
            image.save(
                buffer,
                format="TIFF",
                compression=_TIFF_COMPRESSION[options.tiff_compression],
                **extra,
            )
        elif target == "gif":
            transparency = image.info.get("transparency")
            if transparency is not None:
                image.save(buffer, format="GIF", transparency=transparency)
            else:
                image.save(buffer, format="GIF")
        elif target == "ico":
            if options.ico_multi_size:
                min_side = min(image.size)
                sizes = [size for size in _ICO_SIZES if size <= min_side]
                if sizes:
                    image.save(buffer, format="ICO", sizes=[(size, size) for size in sizes])
                else:
                    # 小于 16px 的合法小图没有可用的标准 ICO 尺寸，按原尺寸写出，
                    # 不能拿 16px 去强行放大（Pillow 会判定“All sizes too large”）。
                    image.save(buffer, format="ICO", sizes=[image.size])
            else:
                image.save(buffer, format="ICO", sizes=[image.size])
        else:
            image.save(buffer, format="PNG", optimize=True, **extra)
        return buffer.getvalue()
