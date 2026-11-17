from __future__ import annotations

import zipfile
from collections.abc import Sequence
from pathlib import Path

from convert_tool.domain.exceptions import ConversionError
from convert_tool.infrastructure.converters.contracts import MAX_IMAGE_FRAMES
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

_pymupdf = load_pymupdf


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

    frames: list[Image.Image] = []
    for path in sources:
        with Image.open(path) as image:
            frame_count = getattr(image, "n_frames", 1)
            if len(frames) + frame_count > MAX_IMAGE_FRAMES:
                raise ConversionError(f"合并图片总帧数超过 {MAX_IMAGE_FRAMES} 帧上限")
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
