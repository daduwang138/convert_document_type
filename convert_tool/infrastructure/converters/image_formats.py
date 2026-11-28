"""图片格式互转：PNG / JPG / BMP / TIFF / WebP 任意方向（Pillow）。

处理几个真实坑：
- PNG 带透明底转 JPG/BMP 会变黑：先合成白底再转；
- 手机照片带 EXIF 方向：先 `exif_transpose` 再转，否则横竖颠倒；
- 多页 TIFF 只取第一帧会丢数据：多帧时输出 ZIP，逐帧一个文件；
- 打印场景关心 DPI：尽量把源文件 DPI 带到目标文件。
"""

from __future__ import annotations

import io
import zipfile

from convert_tool.domain.exceptions import ConversionError

from ..image_support import ensure_image_decodable
from .contracts import MAX_IMAGE_FRAMES, ConversionContext

LOSSLESS_TARGETS = ("png", "bmp", "tiff")
DEFAULT_QUALITY = 90


class PillowImageConverter:
    def __init__(self, target: str, quality: int = DEFAULT_QUALITY) -> None:
        self._target = target
        self._quality = quality

    def convert(self, context: ConversionContext) -> str | None:
        ensure_image_decodable(context.source_path)
        from PIL import Image, ImageOps, ImageSequence

        with Image.open(context.source_path) as image:
            frame_count = getattr(image, "n_frames", 1)
            if frame_count > MAX_IMAGE_FRAMES:
                raise ConversionError(
                    f"图片包含 {frame_count} 帧，超过单次转换上限 {MAX_IMAGE_FRAMES} 帧"
                )
            dpi = image.info.get("dpi")
            frames = [ImageOps.exif_transpose(frame) for frame in ImageSequence.Iterator(image)]

        if not frames:
            raise ConversionError("图片中没有可转换的帧")
        if len(frames) == 1:
            self._save(frames[0], context.target_path, dpi)
            return None

        with zipfile.ZipFile(context.target_path, "w", zipfile.ZIP_DEFLATED) as archive:
            for index, frame in enumerate(frames, start=1):
                buffer = io.BytesIO()
                self._save(frame, buffer, dpi)
                archive.writestr(f"image_{index:03d}.{self._target}", buffer.getvalue())
        return ".zip"

    def _save(self, image, destination, dpi) -> None:
        target = self._target
        extra = {"dpi": dpi} if dpi else {}
        if target in ("jpg", "jpeg"):
            prepared = _flatten(image)
            prepared.save(
                destination,
                format="JPEG",
                quality=self._quality,
                optimize=True,
                progressive=True,
                **extra,
            )
            return
        if target == "webp":
            prepared = image.convert("RGBA") if image.mode in ("P", "LA") else image
            prepared.save(
                destination,
                format="WEBP",
                quality=self._quality,
                method=6,
                **extra,
            )
            return
        if target == "bmp":
            prepared = _flatten(image)
            prepared.save(destination, format="BMP", **extra)
            return
        if target == "tiff":
            prepared = image.convert("RGBA") if image.mode == "P" else image
            prepared.save(
                destination,
                format="TIFF",
                compression="tiff_lzw",
                **extra,
            )
            return
        # png：保留透明通道
        prepared = image.convert("RGBA") if image.mode == "P" else image
        prepared.save(destination, format="PNG", optimize=True, **extra)


def _flatten(image):
    """透明底合成白底，避免转 JPG/BMP 后变黑。"""
    from PIL import Image

    if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.split()[-1])
        return background
    return image.convert("RGB")
