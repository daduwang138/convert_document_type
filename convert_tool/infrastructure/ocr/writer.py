from __future__ import annotations

from pathlib import Path
from typing import Sequence

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import (
    BlobRef,
    Document,
    FileFormat,
    OcrPage,
)


def _pymupdf():
    try:
        import pymupdf
        return pymupdf
    except ImportError:
        import fitz
        return fitz


class PyMuPdfSearchableWriter:
    def __init__(self, storage=None) -> None:
        self._storage = storage

    def _resolve_source(self, document: Document | Path) -> Path:
        if isinstance(document, Path):
            return document
        if self._storage is None:
            raise ConversionError("可搜索文档写入缺少存储解析器")
        return self._storage.path_of(document)

    def _resolve_ref(self, ref: BlobRef | Path) -> Path:
        if isinstance(ref, Path):
            return ref
        if self._storage is None:
            raise ConversionError("可搜索文档写入缺少存储解析器")
        return self._storage.path_of_ref(ref)

    def write(
        self,
        document: Document,
        pages: Sequence[OcrPage],
        ref: BlobRef,
        target_format: FileFormat,
    ) -> None:
        source = self._resolve_source(document)
        target = self._resolve_ref(ref)
        if target_format.value == "txt":
            target.write_text(
                "\n\n".join("\n".join(page.lines) for page in pages),
                encoding="utf-8",
            )
            return
        if target_format.value != "pdf":
            raise ConversionError(f"OCR 不支持输出格式: {target_format}")

        pymupdf = _pymupdf()
        opened = pymupdf.open(source)
        try:
            for index, ocr_page in enumerate(pages):
                if index >= opened.page_count:
                    continue
                page = opened[index]
                if ocr_page.boxes:
                    self._write_positioned(page, ocr_page)
                elif ocr_page.lines:
                    page.insert_text(
                        (10, 10),
                        "\n".join(ocr_page.lines),
                        fontsize=1,
                        fontname="china-s",
                        render_mode=3,
                    )
            opened.save(target, garbage=4, deflate=True)
        finally:
            opened.close()

    def _write_positioned(self, page, ocr_page: OcrPage) -> None:
        rect = page.rect
        geometry = ocr_page.geometry
        for line in ocr_page.boxes:
            if line.bbox is None or not line.text:
                continue
            x0, y0, x1, y1 = geometry.to_pdf_point(line.bbox)
            if x0 >= rect.width or y0 >= rect.height:
                continue
            height = max(4.0, min(24.0, y1 - y0))
            x = max(0.0, min(x0, rect.width - 2))
            y = max(height, min(y1, rect.height - 1))
            page.insert_text(
                (x, y),
                line.text,
                fontsize=height * 0.8,
                fontname="china-s",
                render_mode=3,
            )
