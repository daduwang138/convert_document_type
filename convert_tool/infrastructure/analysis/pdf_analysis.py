from __future__ import annotations

from pathlib import Path

from convert_tool.domain.value_objects import DocumentAnalysis, TextBlock


def _pymupdf():
    try:
        import pymupdf
        return pymupdf
    except ImportError:
        import fitz
        return fitz


class PyMuPdfDocumentAnalyzer:
    def analyze(self, path: Path) -> DocumentAnalysis:
        pymupdf = _pymupdf()
        document = pymupdf.open(path)
        try:
            text_pages = 0
            blocks: list[TextBlock] = []
            for index in range(document.page_count):
                page = document[index]
                if page.get_text("text").strip():
                    text_pages += 1
                for block in page.get_text("blocks", sort=True):
                    x0, y0, x1, y1 = block[:4]
                    content = block[4]
                    if isinstance(content, bytes):
                        blocks.append(
                            TextBlock(
                                page=index,
                                text="",
                                bbox=(x0, y0, x1, y1),
                                kind="image",
                            )
                        )
                    elif isinstance(content, str) and content.strip():
                        blocks.append(
                            TextBlock(
                                page=index,
                                text=content.strip(),
                                bbox=(x0, y0, x1, y1),
                            )
                        )
            page_count = document.page_count
        finally:
            document.close()
        return DocumentAnalysis(
            page_count=page_count,
            text_pages=text_pages,
            scanned_pages=page_count - text_pages,
            blocks=tuple(blocks),
        )
