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
    "psd": (b"8BPS",),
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

_PLAIN_TEXT_FORMATS = frozenset(
    {"txt", "md", "csv", "tsv", "json", "yaml", "yml", "html", "htm", "xml"}
)

# HEIC/HEIF 是 ISO BMFF 容器，major brand 位于 ftyp box 的第 8 字节。
_HEIF_BRANDS = (b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1")


def _is_webp(header: bytes) -> bool:
    return header.startswith(b"RIFF") and header[8:12] == b"WEBP"


def _is_heic(header: bytes) -> bool:
    return header[4:8] == b"ftyp" and header[8:12] in _HEIF_BRANDS


def _is_avif(header: bytes) -> bool:
    return header[4:8] == b"ftyp" and header[8:12] in (b"avif", b"avis", b"mif1", b"msf1")


# 需要看容器结构而非固定前缀的格式；其余格式查 _SIGNATURES 做前缀匹配。
_STRUCTURAL_VALIDATORS = {"webp": _is_webp, "heic": _is_heic, "avif": _is_avif}


class MagicNumberValidator:
    def validate(self, name: str, content: BinaryIO) -> None:
        file_format = FileFormat.from_filename(name)
        if file_format.value in _PLAIN_TEXT_FORMATS:
            return

        structural = _STRUCTURAL_VALIDATORS.get(file_format.value)
        signatures = _SIGNATURES.get(file_format.value, ())
        if structural is None and not signatures:
            return

        position = content.tell()
        try:
            content.seek(0)
            header = content.read(16)
        finally:
            content.seek(position)

        if structural is not None:
            valid = structural(header)
        else:
            valid = any(header.startswith(signature) for signature in signatures)

        if not valid:
            raise UnsupportedFormatError(f"文件 {name} 的内容与扩展名 .{file_format.value} 不符")
