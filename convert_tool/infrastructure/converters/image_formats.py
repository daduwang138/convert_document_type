"""图片格式与像素格式转换（Pillow）。

覆盖 GIF / ICO 在内的常见栅格格式互转，并支持普通模式与高级像素格式面板：
- 文件层：JPG / PNG / BMP / TIFF / WebP / GIF / ICO 任意方向（多帧输出 ZIP）；
- 像素层：RGB / RGBA / 灰度 / 索引色、Alpha 增删/拍平、JPEG 色度采样；
- 输出层：质量/目标体积、尺寸与 DPI、旋转翻转、EXIF 方向摆正、元数据保留/清除。

几个真实坑：
- PNG 带透明底转 JPG/BMP 会变黑：按背景色合成后再转（默认白底）；
- 手机照片带 EXIF 方向：先 `exif_transpose` 再转，否则横竖颠倒；
- 保留 EXIF 时方向标签必须删掉（像素已摆正，否则查看器二次旋转）；
- 多页 TIFF / 动图只取第一帧会丢数据：多帧时输出 ZIP，逐帧一个文件；
- 打印场景关心 DPI：默认把源文件 DPI 带到目标文件，可显式覆盖。
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import ImageExportOptions

from ..image_support import open_image
from .contracts import MAX_IMAGE_FRAMES, ConversionContext
from .input_guard import guard_image

IMAGE_TARGETS = ("png", "jpg", "bmp", "tiff", "webp", "gif", "ico")
LOSSLESS_TARGETS = ("png", "bmp", "tiff", "ico")
DEFAULT_QUALITY = 90

_ALPHA_TARGETS = frozenset({"png", "webp", "tiff", "gif", "ico"})
_EXIF_TARGETS = frozenset({"jpg", "png", "webp", "tiff"})
_DPI_TARGETS = frozenset({"jpg", "png", "webp", "tiff", "bmp"})
_SUBSAMPLING = {"444": 0, "422": 1, "420": 2}
_SHARP_TARGETS = ("jpg", "webp")


def _parse_color(background: str) -> tuple[int, int, int]:
    if background == "white" or background == "keep":
        return (255, 255, 255)
    if background == "black":
        return (0, 0, 0)
    return tuple(int(background[index : index + 2], 16) for index in (1, 3, 5))  # type: ignore[return-value]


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
    except Exception:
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


def _quantize(image, colors: int = 256):
    """索引色转换：统一用中位切分量化到最多 256 色。"""
    from PIL import Image

    rgb = image.convert("RGB")
    return rgb.quantize(colors=colors, method=Image.Quantize.MEDIANCUT)


def _quantize_with_transparency(image, colors: int = 256):
    """索引色且保留透明：用 255 色 + 1 个透明索引，二值化 Alpha。"""
    rgba = image.convert("RGBA")
    alpha = rgba.getchannel("A")
    mask = alpha.point(lambda value: 255 if value < 128 else 0)
    indexed = _quantize(rgba, colors=max(1, colors - 1))
    palette = list(indexed.getpalette() or [])
    if len(palette) < 768:
        palette.extend([0] * (768 - len(palette)))
    indexed.putpalette(palette[:768])
    transparent_index = 255
    indexed.paste(transparent_index, mask=mask)
    indexed.info["transparency"] = transparent_index
    return indexed


def _prepare_pixels(image, target: str, options: ImageExportOptions):
    """按目标格式与像素格式选项处理颜色模型、背景和 Alpha。"""
    keep_alpha = options.background == "keep" and target in _ALPHA_TARGETS
    color = _parse_color(options.background)

    if options.color_mode == "indexed":
        base = image if keep_alpha and options.color_mode == "indexed" else _flatten(image, color)
        if keep_alpha and _has_alpha(image):
            return _quantize_with_transparency(image)
        return _quantize(base)

    if options.color_mode == "gray":
        return _flatten(image, color).convert("L")

    if options.color_mode == "rgb":
        return _flatten(image, color)

    if options.color_mode == "rgba":
        if keep_alpha:
            return image.convert("RGBA")
        return _flatten(image, color)

    # auto：不支持透明的目标必须拍平；支持透明的目标保留原有模式。
    if not keep_alpha and _has_alpha(image):
        return _flatten(image, color)
    if image.mode == "P":
        if target in ("gif", "png", "tiff", "ico"):
            return image
        return image.convert("RGBA" if "transparency" in image.info else "RGB")
    if image.mode == "LA" and target in ("png", "webp", "tiff"):
        return image
    if image.mode not in ("1", "L", "P", "RGB", "RGBA", "LA", "I", "F", "I;16"):
        return image.convert("RGB")
    return image


def _prepare_for_target(image, target: str, options: ImageExportOptions):
    from PIL import Image

    prepared = _prepare_pixels(image, target, options)
    color = _parse_color(options.background)
    if target == "jpg":
        if prepared.mode not in ("L", "RGB", "CMYK"):
            prepared = _flatten(prepared, color)
        return prepared
    if target == "bmp":
        if prepared.mode not in ("1", "L", "P", "RGB"):
            prepared = _flatten(prepared, color)
        return prepared
    if target == "webp":
        if prepared.mode == "P":
            prepared = prepared.convert("RGBA" if "transparency" in prepared.info else "RGB")
        elif prepared.mode == "LA":
            prepared = prepared.convert("RGBA")
        elif prepared.mode not in ("RGB", "RGBA"):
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
            return _quantize_with_transparency(prepared)
        return _quantize(_flatten(prepared, color))
    if target == "ico":
        if prepared.mode not in ("RGB", "RGBA"):
            prepared = prepared.convert("RGBA" if _has_alpha(prepared) else "RGB")
        if max(prepared.size) > 256:
            prepared.thumbnail((256, 256), Image.Resampling.LANCZOS)
        return prepared
    return prepared


class PillowImageConverter:
    def __init__(self, target: str, quality: int = DEFAULT_QUALITY) -> None:
        self._target = target
        self._quality = quality

    @guard_image
    def convert(self, context: ConversionContext) -> str | None:
        from PIL import ImageOps, ImageSequence

        options = context.image_options or ImageExportOptions(quality=self._quality)
        with open_image(context.source_path) as image:
            frame_count = getattr(image, "n_frames", 1)
            if frame_count > MAX_IMAGE_FRAMES:
                raise ConversionError(
                    f"图片包含 {frame_count} 帧，超过单次转换上限 {MAX_IMAGE_FRAMES} 帧"
                )
            dpi = options.dpi if options.dpi is not None else image.info.get("dpi")
            frames = [ImageOps.exif_transpose(frame) for frame in ImageSequence.Iterator(image)]
            exif = _exif_bytes(image, options.metadata)

        if not frames:
            raise ConversionError("图片中没有可转换的帧")
        # 先按 EXIF 方向摆正，再处理/序列化 EXIF：避免删除方向标签影响后续帧的摆正。
        prepared = [_transform(frame, options) for frame in frames]
        if len(prepared) == 1:
            self._save(prepared[0], context.target_path, options, dpi, exif)
            return None

        with zipfile.ZipFile(context.target_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for index, frame in enumerate(prepared, start=1):
                buffer = io.BytesIO()
                self._save(frame, buffer, options, dpi, exif)
                archive.writestr(f"image_{index:03d}.{self._target}", buffer.getvalue())
        return ".zip"

    def _save(self, image, destination: Path | io.BytesIO, options, dpi, exif) -> None:
        frame = _prepare_for_target(image, self._target, options)
        if self._target in _SHARP_TARGETS and options.target_size_kb is not None:
            data = self._encode_with_limit(frame, options, dpi, exif)
        else:
            data = self._encode(frame, options.quality, options, dpi, exif)
        if isinstance(destination, Path):
            destination.write_bytes(data)
        else:
            destination.write(data)

    def _encode_with_limit(self, frame, options, dpi, exif) -> bytes:
        """在质量范围内二分，找不超过目标体积的最高质量；最低质量仍超限则用最低档。"""
        limit = int(options.target_size_kb or 0) * 1024
        ceiling = max(1, min(100, options.quality))
        floor = 1
        best: bytes | None = None
        while floor <= ceiling:
            mid = (floor + ceiling) // 2
            data = self._encode(frame, mid, options, dpi, exif)
            if len(data) <= limit:
                best = data
                floor = mid + 1
            else:
                ceiling = mid - 1
        if best is not None:
            return best
        return self._encode(frame, 1, options, dpi, exif)

    def _encode(self, image, quality: int, options, dpi, exif) -> bytes:
        target = self._target
        extra: dict[str, object] = {}
        if dpi and target in _DPI_TARGETS:
            extra["dpi"] = (dpi, dpi) if isinstance(dpi, (int, float)) else dpi
        if exif and target in _EXIF_TARGETS:
            extra["exif"] = exif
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
        elif target == "bmp":
            image.save(buffer, format="BMP", **extra)
        elif target == "tiff":
            image.save(buffer, format="TIFF", compression="tiff_lzw", **extra)
        elif target == "gif":
            transparency = image.info.get("transparency")
            if transparency is not None:
                image.save(buffer, format="GIF", transparency=transparency)
            else:
                image.save(buffer, format="GIF")
        elif target == "ico":
            image.save(buffer, format="ICO", sizes=[image.size])
        else:
            image.save(buffer, format="PNG", optimize=True, **extra)
        return buffer.getvalue()
