from __future__ import annotations

from convert_tool.domain.exceptions import ConversionError

from .contracts import ConversionContext


class ImageToPdfConverter:
    def convert(self, context: ConversionContext) -> None:
        from PIL import Image, ImageSequence

        with Image.open(context.source_path) as image:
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
