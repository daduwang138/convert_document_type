from __future__ import annotations

from convert_tool.domain.exceptions import ConversionError

from .contracts import MAX_IMAGE_FRAMES, ConversionContext


class ImageToPdfConverter:
    def convert(self, context: ConversionContext) -> None:
        from PIL import Image, ImageSequence

        with Image.open(context.source_path) as image:
            frame_count = getattr(image, "n_frames", 1)
            if frame_count > MAX_IMAGE_FRAMES:
                raise ConversionError(
                    f"图片包含 {frame_count} 帧，超过单次导出上限 {MAX_IMAGE_FRAMES} 帧"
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
