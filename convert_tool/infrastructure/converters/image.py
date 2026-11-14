from __future__ import annotations

from .contracts import ConversionContext


class ImageToPdfConverter:
    def convert(self, context: ConversionContext) -> None:
        from PIL import Image

        with Image.open(context.source_path) as image:
            image.convert("RGB").save(context.target_path, format="PDF", resolution=150.0)
