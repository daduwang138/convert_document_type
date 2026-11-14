from __future__ import annotations

from convert_tool.domain.exceptions import ConversionError

from .contracts import ConversionContext


def _pymupdf():
    try:
        import pymupdf
        return pymupdf
    except ImportError:
        import fitz
        return fitz


class PdfToTextConverter:
    def convert(self, context: ConversionContext) -> None:
        pymupdf = _pymupdf()
        document = pymupdf.open(context.source_path)
        try:
            text = "\n\n".join(page.get_text("text") for page in document)
        finally:
            document.close()
        context.target_path.write_text(text, encoding="utf-8")


class PdfToImageConverter:
    def convert(self, context: ConversionContext) -> None:
        from PIL import Image

        pymupdf = _pymupdf()
        target = context.key.target.value
        if target not in ("png", "tiff"):
            raise ConversionError(f"不支持的图片目标格式: {target}")

        document = pymupdf.open(context.source_path)
        try:
            if document.page_count == 0:
                raise ConversionError("PDF 中没有可导出的页面")
            indices = (0,) if target == "png" else range(document.page_count)
            images = []
            for index in indices:
                pixmap = document[index].get_pixmap(
                    matrix=pymupdf.Matrix(1.6, 1.6), alpha=False
                )
                images.append(
                    Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
                )
        finally:
            document.close()

        if target == "png":
            images[0].save(context.target_path, format="PNG")
        else:
            images[0].save(
                context.target_path,
                format="TIFF",
                save_all=True,
                append_images=images[1:],
                compression="tiff_lzw",
            )


class PdfToDocxConverter:
    def convert(self, context: ConversionContext) -> None:
        from pdf2docx import Converter

        converter = Converter(str(context.source_path))
        try:
            converter.convert(str(context.target_path), start=0, end=None)
        finally:
            converter.close()
