from __future__ import annotations

import subprocess
import tempfile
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


class TesseractOcrEngine:
    def __init__(self, executable: str, languages: tuple[str, ...] = ()) -> None:
        self._executable = executable
        self._languages = languages
        self._status = OcrStatus(
            engine="tesseract",
            available=True,
            reason=f"语言包: {'+'.join(languages) if languages else '默认'}",
        )

    @property
    def status(self) -> OcrStatus:
        return self._status

    def recognize(self, source: Path) -> tuple[OcrPage, ...]:
        images = render_pages(source)
        pages: list[OcrPage] = []
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for index, image in enumerate(images):
                image_path = root / f"page_{index:03d}.png"
                image_path.write_bytes(image)
                command = [self._executable, str(image_path), "stdout"]
                if self._languages:
                    command.extend(["-l", "+".join(self._languages)])
                try:
                    completed = subprocess.run(
                        command,
                        capture_output=True,
                        text=True,
                        errors="replace",
                        timeout=120,
                        check=False,
                    )
                except subprocess.TimeoutExpired as error:
                    raise ConversionError("Tesseract 识别超时（超过 120 秒）") from error
                except OSError as error:
                    raise ConversionError(f"无法启动 Tesseract: {error}") from error
                if completed.returncode != 0:
                    detail = (completed.stderr or completed.stdout or "").strip()
                    raise ConversionError(f"Tesseract 识别失败: {detail}")
                lines = tuple(
                    line.strip() for line in completed.stdout.splitlines() if line.strip()
                )
                pages.append(OcrPage(page=index, lines=lines))
        return tuple(pages)
