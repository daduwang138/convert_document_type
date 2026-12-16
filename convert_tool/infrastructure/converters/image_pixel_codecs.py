"""无第三方依赖的 16-bit PNG/TIFF 与 TIFF LZW 编码器。

Pillow 只支持 16-bit 灰度（I;16），不支持 16-bit RGB/RGBA 写入。这里按 PNG/TIFF
规范直接写容器：8-bit 源提升到 16-bit 时采用 v*257 等比例扩展，灰度 16-bit 源保留
原始采样值；同时补齐 DPI、EXIF 与 ICC 元数据，避免 16-bit 导出比 8-bit 丢信息。
"""

from __future__ import annotations

import struct
import sys
import zlib


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    )


def _double_bytes(data: bytes) -> bytes:
    """把 8-bit 采样 v 变成大端 16-bit 采样 v*257（字节为 [v, v]）。"""
    out = bytearray(len(data) * 2)
    out[0::2] = data
    out[1::2] = data
    return bytes(out)


def _dpi_pair(dpi: object) -> tuple[float | None, float | None]:
    if dpi is None:
        return None, None
    if isinstance(dpi, (tuple, list)):
        if len(dpi) >= 2:
            return float(dpi[0]), float(dpi[1])
        if len(dpi) == 1:
            return float(dpi[0]), float(dpi[0])
        return None, None
    if isinstance(dpi, (int, float)):
        return float(dpi), float(dpi)
    return None, None


def _png_payload(image) -> tuple[int, bytes, int]:
    """返回 (PNG color type, 大端 16-bit 行数据, 每行字节数)。"""
    mode = image.mode
    if mode in ("I;16", "I;16L", "I;16B", "I;16N"):
        raw = image.tobytes()
        if sys.byteorder == "little":
            swapped = bytearray(raw)
            swapped[0::2] = raw[1::2]
            swapped[1::2] = raw[0::2]
            raw = bytes(swapped)
        return 0, raw, image.width * 2
    if mode == "L":
        raw = image.tobytes()
        return 0, _double_bytes(raw), image.width * 2
    if mode == "LA":
        image = image.convert("RGBA")
        mode = "RGBA"
    if mode == "P":
        image = image.convert("RGBA" if "transparency" in image.info else "RGB")
        mode = image.mode
    if mode == "RGB":
        return 2, _double_bytes(image.tobytes()), image.width * 6
    if mode == "RGBA":
        return 6, _double_bytes(image.tobytes()), image.width * 8
    image = image.convert("RGB")
    return 2, _double_bytes(image.tobytes()), image.width * 6


def encode_png16(
    image,
    *,
    dpi: object = None,
    exif: bytes | None = None,
    icc: bytes | None = None,
) -> bytes:
    color_type, raw, row_bytes = _png_payload(image)
    width, height = image.size
    ihdr = struct.pack(">IIBBBBB", width, height, 16, color_type, 0, 0, 0)
    chunks = [b"\x89PNG\r\n\x1a\n", _png_chunk(b"IHDR", ihdr)]
    x_dpi, y_dpi = _dpi_pair(dpi)
    if x_dpi and y_dpi:
        ppm_x = max(1, round(x_dpi / 0.0254))
        ppm_y = max(1, round(y_dpi / 0.0254))
        chunks.append(_png_chunk(b"pHYs", struct.pack(">IIB", ppm_x, ppm_y, 1)))
    if icc:
        chunks.append(_png_chunk(b"iCCP", b"ICC Profile\x00\x00" + zlib.compress(icc, 9)))
    if exif:
        payload = exif[6:] if exif.startswith(b"Exif\x00\x00") else exif
        chunks.append(_png_chunk(b"eXIf", payload))
    filtered = b"".join(
        b"\x00" + raw[row * row_bytes : (row + 1) * row_bytes] for row in range(height)
    )
    chunks.append(_png_chunk(b"IDAT", zlib.compress(filtered, 6)))
    chunks.append(_png_chunk(b"IEND", b""))
    return b"".join(chunks)


def tiff_lzw_encode(data: bytes) -> bytes:
    """TIFF LZW（MSB 先写、early change）编码。"""
    clear_code, eoi_code = 256, 257
    table = {bytes([value]): value for value in range(256)}
    next_code = 258
    code_size = 9
    out = bytearray()
    bit_buffer = 0
    bit_count = 0

    def emit(code: int, size: int) -> None:
        nonlocal bit_buffer, bit_count
        bit_buffer = (bit_buffer << size) | code
        bit_count += size
        while bit_count >= 8:
            bit_count -= 8
            out.append((bit_buffer >> bit_count) & 0xFF)

    emit(clear_code, code_size)
    if data:
        current = data[0:1]
        for value in data[1:]:
            candidate = current + bytes([value])
            if candidate in table:
                current = candidate
                continue
            emit(table[current], code_size)
            if next_code < 4094:
                table[candidate] = next_code
                next_code += 1
                if next_code == (1 << code_size) and code_size < 12:
                    code_size += 1
            else:
                emit(clear_code, code_size)
                table = {bytes([byte]): byte for byte in range(256)}
                next_code = 258
                code_size = 9
            current = bytes([value])
        emit(table[current], code_size)
    emit(eoi_code, code_size)
    if bit_count:
        out.append((bit_buffer << (8 - bit_count)) & 0xFF)
    return bytes(out)


def _compress_tiff16(raw: bytes, compression: str) -> tuple[int, bytes]:
    if compression == "none":
        return 1, raw
    if compression == "zip":
        return 8, zlib.compress(raw)
    if compression == "lzw":
        return 5, tiff_lzw_encode(raw)
    raise ValueError(f"16-bit TIFF 不支持压缩方式: {compression}")


def _build_tiff16_page(
    image,
    *,
    compression: str,
    dpi: object,
    icc: bytes | None,
    ifd_offset: int,
    next_ifd_offset: int,
) -> bytes:
    if image.mode == "RGBA":
        samples, extra = 4, True
    elif image.mode == "RGB":
        samples, extra = 3, False
    else:
        raise ValueError("encode_tiff16 仅支持 RGB/RGBA 图像")

    width, height = image.size
    raw = _double_bytes(image.tobytes())
    compression_code, pixel_data = _compress_tiff16(raw, compression)
    x_dpi, y_dpi = _dpi_pair(dpi) or (72.0, 72.0)
    x_dpi = x_dpi or 72.0
    y_dpi = y_dpi or 72.0

    specs: list[tuple[int, int, int, bytes]] = []

    def add_inline(tag: int, type_id: int, value: int, size: int) -> None:
        if size == 2:
            payload = struct.pack("<H", value)
        else:
            payload = struct.pack("<I", value)
        specs.append((tag, type_id, 1, payload))

    bits_payload = b"".join(struct.pack("<H", 16) for _ in range(samples))
    specs.append((258, 3, samples, bits_payload))
    add_inline(256, 4, width, 4)  # ImageWidth
    add_inline(257, 4, height, 4)  # ImageLength
    add_inline(259, 3, compression_code, 2)  # Compression
    add_inline(262, 3, 2, 2)  # PhotometricInterpretation RGB
    specs.append((273, 4, 1, b""))  # StripOffsets 占位
    add_inline(277, 3, samples, 2)  # SamplesPerPixel
    add_inline(278, 4, height, 4)  # RowsPerStrip
    add_inline(279, 4, len(pixel_data), 4)  # StripByteCounts
    specs.append((282, 5, 1, struct.pack("<II", round(x_dpi), 1)))
    specs.append((283, 5, 1, struct.pack("<II", round(y_dpi), 1)))
    add_inline(284, 3, 1, 2)  # PlanarConfiguration chunky
    add_inline(296, 3, 2, 2)  # ResolutionUnit inch
    add_inline(339, 3, 1, 2)  # SampleFormat unsigned
    if extra:
        add_inline(338, 3, 2, 2)  # ExtraSamples unassociated alpha
    if icc:
        specs.append((34675, 7, len(icc), icc))
    specs.sort(key=lambda item: item[0])

    ifd_size = 2 + 12 * len(specs) + 4
    extra_offset = ifd_offset + ifd_size
    if extra_offset % 2:
        extra_offset += 1

    extra_parts = bytearray()
    resolved: list[tuple[int, int, int, bytes]] = []
    for tag, type_id, count, payload in specs:
        if tag == 273:
            resolved.append((tag, type_id, count, b""))
            continue
        if type_id == 5 or len(payload) > 4:
            if len(extra_parts) % 2:
                extra_parts.append(0)
            offset = extra_offset + len(extra_parts)
            resolved.append((tag, type_id, count, struct.pack("<I", offset)))
            extra_parts.extend(payload)
        else:
            resolved.append((tag, type_id, count, payload.ljust(4, b"\x00")))
    if len(extra_parts) % 2:
        extra_parts.append(0)
    strip_offset = extra_offset + len(extra_parts)

    final_entries = []
    for tag, type_id, count, value_field in resolved:
        if tag == 273:
            value_field = struct.pack("<I", strip_offset)
        final_entries.append(struct.pack("<HHI", tag, type_id, count) + value_field)
    final_entries.sort(key=lambda entry: struct.unpack("<H", entry[:2])[0])

    ifd = (
        struct.pack("<H", len(final_entries))
        + b"".join(final_entries)
        + struct.pack("<I", next_ifd_offset)
    )
    padding = b"\x00" * (extra_offset - ifd_offset - len(ifd))
    return ifd + padding + bytes(extra_parts) + pixel_data


def encode_tiff16(
    image,
    *,
    compression: str = "lzw",
    dpi: object = None,
    icc: bytes | None = None,
) -> bytes:
    """写单页 16-bit RGB/RGBA TIFF（strip 布局），支持 none/lzw/zip。"""
    header = b"II*\x00" + struct.pack("<I", 8)
    page = _build_tiff16_page(
        image,
        compression=compression,
        dpi=dpi,
        icc=icc,
        ifd_offset=8,
        next_ifd_offset=0,
    )
    return header + page


def encode_tiff16_pages(
    images: list,
    *,
    compression: str = "lzw",
    dpi: object = None,
    icc: bytes | None = None,
) -> bytes:
    """写多页 16-bit RGB/RGBA TIFF，每页一个 IFD，页间用 next IFD 指针串联。"""
    header = b"II*\x00" + struct.pack("<I", 8)
    chunks: list[bytes] = []
    base = 8
    for index, image in enumerate(images):
        probe = _build_tiff16_page(
            image,
            compression=compression,
            dpi=dpi,
            icc=icc,
            ifd_offset=base,
            next_ifd_offset=0,
        )
        next_base = base + len(probe)
        if index == len(images) - 1:
            next_ifd = 0
        else:
            next_ifd = next_base
        page = _build_tiff16_page(
            image,
            compression=compression,
            dpi=dpi,
            icc=icc,
            ifd_offset=base,
            next_ifd_offset=next_ifd,
        )
        chunks.append(page)
        base = next_base
    return header + b"".join(chunks)
