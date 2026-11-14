from __future__ import annotations

from pathlib import Path
from typing import Sequence

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import FileFormat, OcrPage


def _pymupdf():
    try:
        import pymupdf
        return pymupdf
    except ImportError:
        import fitz
        return fitz


class PyMuPdfSearchableWriter:
    def write(
        self,
        source: Path,
        pages: Sequence[OcrPage],
        target: Path,
        target_format: FileFormat,
    ) -> None:
        if target_format.value == "txt":
            target.write_text(
                "\n\n".join("\n".join(page.lines) for page in pages),
                encoding="utf-8",
            )
            return
        if target_format.value != "pdf":
            raise ConversionError(f"OCR 不支持输出格式: {target_format}")

        pymupdf = _pymupdf()
        document = pymupdf.open(source)
        try:
            for index, ocr_page in enumerate(pages):
                if index >= document.page_count or not ocr_page.lines:
                    continue
                page = document[index]
                page.insert_text(
                    (10, 10),
                    "\n".join(ocr_page.lines),
                    fontsize=1,
                    fontname="china-s",
                    render_mode=3,
                )
            document.save(target, garbage=4, deflate=True)
        finally:
            document.close()
