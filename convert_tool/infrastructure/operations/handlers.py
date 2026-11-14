from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Sequence

from convert_tool.domain.exceptions import ConversionError


def _pymupdf():
    try:
        import pymupdf
        return pymupdf
    except ImportError:
        import fitz
        return fitz


def merge_pdfs(sources: Sequence[Path], target: Path) -> None:
    pymupdf = _pymupdf()
    merged = pymupdf.open()
    try:
        for path in sources:
            source = pymupdf.open(str(path))
            try:
                merged.insert_pdf(source)
            finally:
                source.close()
        merged.save(str(target), garbage=4, deflate=True)
    finally:
        merged.close()


def split_pdf(sources: Sequence[Path], target: Path) -> None:
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            for index in range(document.page_count):
                single = pymupdf.open()
                try:
                    single.insert_pdf(document, from_page=index, to_page=index)
                    archive.writestr(
                        f"page_{index + 1:03d}.pdf",
                        single.tobytes(garbage=4, deflate=True),
                    )
                finally:
                    single.close()
    finally:
        document.close()


def compress_pdf(sources: Sequence[Path], target: Path) -> None:
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        document.save(str(target), garbage=4, deflate=True, clean=True)
    finally:
        document.close()


def images_to_pdf(sources: Sequence[Path], target: Path) -> None:
    from PIL import Image, ImageSequence

    frames = []
    for path in sources:
        with Image.open(path) as image:
            for frame in ImageSequence.Iterator(image):
                frames.append(frame.convert("RGB"))
    if not frames:
        raise ConversionError("没有可导出的图片帧")
    frames[0].save(
        target,
        format="PDF",
        resolution=150.0,
        save_all=True,
        append_images=frames[1:],
    )
