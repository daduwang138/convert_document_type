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
            pages = []
            for page in document:
                context.abort_if_requested()
                pages.append(page.get_text("text"))
        finally:
            document.close()
        if not any(page.strip() for page in pages):
            raise ConversionError(
                "该 PDF 没有文本层（疑似扫描件或纯图片），请先进行 OCR，或改用 PNG / TIFF 导出"
            )
        context.target_path.write_text("\n\n".join(pages), encoding="utf-8")


class PdfToImageConverter:
    def __init__(self, zoom: float = 1.6, max_pages: int = 200) -> None:
        self._zoom = zoom
        self._max_pages = max_pages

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
            if document.page_count > self._max_pages:
                raise ConversionError(
                    f"PDF 共 {document.page_count} 页，超过单任务上限 {self._max_pages} 页，请先拆分后再转换"
                )
            indices = (0,) if target == "png" else range(document.page_count)
            matrix = pymupdf.Matrix(self._zoom, self._zoom)
            images = []
            for index in indices:
                context.abort_if_requested()
                pixmap = document[index].get_pixmap(matrix=matrix, alpha=False)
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
