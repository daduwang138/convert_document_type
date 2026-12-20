"""漫画包（.cbz）→ PDF：zip 内的图片按文件名顺序合成多页 PDF。

只做「图片顺序合 PDF」，不解析漫画元数据；CBR（rar）需要外部解压器，不做。
"""

from __future__ import annotations

import tempfile
import zipfile
from pathlib import Path

from convert_tool.domain.exceptions import ConversionError

from .contracts import MAX_IMAGE_FRAMES, ConversionContext
from .input_guard import check_archive_limits

_IMAGE_SUFFIXES = {
    ".jpg",
    ".jpeg",
    ".png",
    ".webp",
    ".bmp",
    ".gif",
    ".tiff",
    ".tif",
    ".heic",
    ".heif",
}


def _image_names(archive: zipfile.ZipFile) -> list[str]:
    names = [
        name
        for name in archive.namelist()
        if not name.endswith("/") and Path(name).suffix.lower() in _IMAGE_SUFFIXES
    ]
    return sorted(names)


class CbzToPdfConverter:
    def convert(self, context: ConversionContext) -> None:
        from .image import embed_images_to_pdf

        try:
            archive = zipfile.ZipFile(context.source_path)
        except zipfile.BadZipFile as error:
            raise ConversionError("不是有效的 CBZ（zip 容器损坏）") from error
        with archive:
            check_archive_limits(archive, context.source_path, "CBZ")
            names = _image_names(archive)
            if not names:
                raise ConversionError("CBZ 中没有可用的图片页")
            if len(names) > MAX_IMAGE_FRAMES:
                raise ConversionError(
                    f"CBZ 含 {len(names)} 页，超过单次导出上限 {MAX_IMAGE_FRAMES} 页"
                )
            with tempfile.TemporaryDirectory(prefix="cbz-") as temp:
                paths: list[Path] = []
                for index, name in enumerate(names):
                    suffix = Path(name).suffix.lower()
                    page = Path(temp) / f"{index:05d}{suffix}"
                    page.write_bytes(archive.read(name))
                    paths.append(page)
                context.abort_if_requested()
                embed_images_to_pdf(
                    paths,
                    context.target_path,
                    max_frames=MAX_IMAGE_FRAMES,
                    limit_message=f"CBZ 页数超过 {MAX_IMAGE_FRAMES} 页上限",
                )
