from __future__ import annotations

from convert_tool.domain.exceptions import ConversionError

from .contracts import ConversionContext

# 多帧图片转 PDF 需要全部帧同时驻留内存（PIL save_all 的约束）。
_MAX_FRAMES = 200


class ImageToPdfConverter:
    def convert(self, context: ConversionContext) -> None:
        from PIL import Image, ImageSequence

        with Image.open(context.source_path) as image:
            frame_count = getattr(image, "n_frames", 1)
            if frame_count > _MAX_FRAMES:
                raise ConversionError(
                    f"图片包含 {frame_count} 帧，超过单次导出上限 {_MAX_FRAMES} 帧"
                )
            frames = [frame.convert("RGB") for frame in ImageSequence.Iterator(image)]

        if not frames:
            raise ConversionError("图片中没有可导出的帧")

        frames[0].save(
            context.target_path,
            format="PDF",
            resolution=150.0,
            save_all=True,
            append_images=frames[1:],
        )
