from __future__ import annotations

from pathlib import Path

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import OcrPage, OcrStatus


def _pymupdf():
    try:
        import pymupdf
        return pymupdf
    except ImportError:
        import fitz
        return fitz


def render_pages(source: Path, zoom: float = 2.0) -> list[bytes]:
    pymupdf = _pymupdf()
    document = pymupdf.open(source)
    try:
        matrix = pymupdf.Matrix(zoom, zoom)
        return [
            document[index].get_pixmap(matrix=matrix, alpha=False).tobytes("png")
            for index in range(document.page_count)
        ]
    finally:
        document.close()


class UnavailableOcrEngine:
    def __init__(self, reason: str) -> None:
        self._status = OcrStatus(engine="none", available=False, reason=reason)

    @property
    def status(self) -> OcrStatus:
        return self._status

    def recognize(self, source: Path) -> tuple[OcrPage, ...]:
        raise ConversionError(self._status.reason)


class RapidOcrEngine:
    def __init__(self) -> None:
        self._status = OcrStatus(engine="rapidocr-onnxruntime", available=True)

    @property
    def status(self) -> OcrStatus:
        return self._status

    def recognize(self, source: Path) -> tuple[OcrPage, ...]:
        from rapidocr_onnxruntime import RapidOCR

        engine = RapidOCR()
        pages: list[OcrPage] = []
        for index, image in enumerate(render_pages(source)):
            result, _ = engine(image)
            lines = tuple(str(item[1]) for item in result) if result else ()
            pages.append(OcrPage(page=index, lines=lines))
        return tuple(pages)
