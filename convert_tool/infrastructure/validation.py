from __future__ import annotations

from typing import BinaryIO

from convert_tool.domain.exceptions import UnsupportedFormatError
from convert_tool.domain.value_objects import FileFormat

_SIGNATURES: dict[str, tuple[bytes, ...]] = {
    "pdf": (b"%PDF",),
    "png": (b"\x89PNG\r\n\x1a\n",),
    "jpg": (b"\xff\xd8\xff",),
    "gif": (b"GIF87a", b"GIF89a"),
    "bmp": (b"BM",),
    "tiff": (b"II*\x00", b"MM\x00*"),
    "webp": (b"RIFF",),
    "docx": (b"PK",),
    "xlsx": (b"PK",),
    "pptx": (b"PK",),
    "odt": (b"PK",),
    "ods": (b"PK",),
    "odp": (b"PK",),
    "zip": (b"PK",),
    "doc": (b"\xd0\xcf\x11\xe0",),
    "xls": (b"\xd0\xcf\x11\xe0",),
    "ppt": (b"\xd0\xcf\x11\xe0",),
    "rtf": (b"{\\rtf",),
}

_PLAIN_TEXT_FORMATS = frozenset({"txt", "md", "csv", "json", "html", "htm", "xml"})


class MagicNumberValidator:
    def validate(self, name: str, content: BinaryIO) -> None:
        file_format = FileFormat.from_filename(name)
        if file_format.value in _PLAIN_TEXT_FORMATS:
            return

        signatures = _SIGNATURES.get(file_format.value)
        if signatures is None:
            return

        position = content.tell()
        try:
            content.seek(0)
            header = content.read(16)
        finally:
            content.seek(position)

        if file_format.value == "webp":
            valid = header.startswith(b"RIFF") and header[8:12] == b"WEBP"
        else:
            valid = any(header.startswith(signature) for signature in signatures)

        if not valid:
            raise UnsupportedFormatError(
                f"文件 {name} 的内容与扩展名 .{file_format.value} 不符"
            )
