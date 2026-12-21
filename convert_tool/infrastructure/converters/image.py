"""图片 → PDF：原图位流直嵌（不重编码），多帧逐页。

早先用 Pillow 的 `save(format="PDF", resolution=150)`，等于把每张图重新编码成
150 DPI 的 JPEG，打印会发虚。这里改为用 PyMuPDF 的 `insert_image(stream=...)`
把原始字节直接塞进 PDF：JPEG 仍是 JPEG，PNG 仍是 PNG，画质零损失。
多帧图片（多页 TIFF、GIF）逐帧转成 PNG 字节再嵌入——PNG 无损，且逐页对应。
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from pathlib import Path

from convert_tool.domain.exceptions import ConversionError

from ..image_support import open_image
from .contracts import MAX_IMAGE_FRAMES, ConversionContext
from .input_guard import guard_image

DEFAULT_DPI = 96.0
MAX_PAGE_POINTS = 14400.0  # PDF 单边上限（200 英寸）
# PyMuPDF 的 insert_image 能直接识别的容器；其余（WEBP、HEIC）先经 Pillow 转 PNG 位流。
_RAW_EMBED = frozenset({"JPEG", "PNG", "BMP", "GIF", "TIFF", "JPX", "JP2"})


def _dpi_of(image) -> tuple[float, float]:
    raw = image.info.get("dpi") or (DEFAULT_DPI, DEFAULT_DPI)
    try:
        if isinstance(raw, (int, float)):
            value = float(raw)
            return (value, value) if value >= 10 else (DEFAULT_DPI, DEFAULT_DPI)
        x, y = raw
        x_value = float(x)
        y_value = float(y)
    except (TypeError, ValueError):
        return (DEFAULT_DPI, DEFAULT_DPI)
    return (
        x_value if x_value >= 10 else DEFAULT_DPI,
        y_value if y_value >= 10 else DEFAULT_DPI,
    )


def _page_size(pixels: tuple[int, int], dpi: tuple[float, float]) -> tuple[float, float]:
    width = min(pixels[0] * 72.0 / dpi[0], MAX_PAGE_POINTS)
    height = min(pixels[1] * 72.0 / dpi[1], MAX_PAGE_POINTS)
    return (max(width, 1.0), max(height, 1.0))


def embed_images_to_pdf(
    sources: Sequence[Path],
    target: Path,
    *,
    max_frames: int = MAX_IMAGE_FRAMES,
    limit_message: str | None = None,
) -> int:
    """把若干图片（含多帧）按顺序写成 PDF，返回页数。

    边解码边写入页面，不把所有帧的字节先攒进内存列表；单帧可直嵌格式直接按路径
    交给 PyMuPDF，避免整份文件再读一遍。
    """
    import pymupdf
    from PIL import ImageSequence

    document = pymupdf.open()
    written = 0
    try:
        for path in sources:
            with open_image(path) as image:
                source_format = (getattr(image, "format", "") or "").upper()
                # PSD 只导出合并后的合成图；不能遍历图层（ImageSequence 会 seek 到图层）。
                frame_count = 1 if source_format == "PSD" else getattr(image, "n_frames", 1)
                if written + frame_count > max_frames:
                    raise ConversionError(
                        limit_message
                        or f"图片包含 {frame_count} 帧，超过单次导出上限 {max_frames} 帧"
                    )
                dpi = _dpi_of(image)
                if frame_count > 1:
                    for frame in ImageSequence.Iterator(image):
                        buffer = io.BytesIO()
                        frame.save(buffer, format="PNG")
                        width, height = _page_size(frame.size, dpi)
                        page = document.new_page(width=width, height=height)
                        page.insert_image(page.rect, stream=buffer.getvalue())
                        written += 1
                elif image.format in _RAW_EMBED:
                    width, height = _page_size(image.size, dpi)
                    page = document.new_page(width=width, height=height)
                    page.insert_image(page.rect, filename=str(path))
                    written += 1
                else:
                    # PyMuPDF 不认识 WEBP / HEIC / AVIF / PSD 容器，先无损解码为 PNG 再嵌入。
                    buffer = io.BytesIO()
                    image.save(buffer, format="PNG")
                    width, height = _page_size(image.size, dpi)
                    page = document.new_page(width=width, height=height)
                    page.insert_image(page.rect, stream=buffer.getvalue())
                    written += 1

        if written == 0:
            raise ConversionError("图片中没有可导出的帧")
        document.save(str(target), garbage=4, deflate=True)
        return written
    finally:
        document.close()


class ImageToPdfConverter:
    @guard_image
    def convert(self, context: ConversionContext) -> None:
        embed_images_to_pdf([context.source_path], context.target_path)
