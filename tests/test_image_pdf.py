"""图片 → PDF：逐帧写入不整份读入内存，异常 DPI 元数据回退默认值。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from convert_tool.infrastructure.converters.image import (
    DEFAULT_DPI,
    ImageToPdfConverter,
    _dpi_of,
    embed_images_to_pdf,
)


def _png(path: Path, size: tuple[int, int] = (40, 30)) -> Path:
    from PIL import Image

    Image.new("RGB", size, "white").save(path)
    return path


def _gif(path: Path, frames: int = 3) -> Path:
    from PIL import Image

    images = [Image.new("RGB", (20, 20), (index * 40, 100, 150)) for index in range(frames)]
    images[0].save(path, save_all=True, append_images=images[1:], duration=50, loop=0)
    return path


def _pdf_pages(path: Path) -> int:
    import pymupdf

    document = pymupdf.open(str(path))
    try:
        return document.page_count
    finally:
        document.close()


def test_single_raw_image_is_embedded_without_python_read(tmp_path, monkeypatch):
    source = _png(tmp_path / "a.png")
    out = tmp_path / "out.pdf"

    def forbidden(self):
        raise AssertionError("单帧可直嵌图片不应整份读入 Python 内存")

    monkeypatch.setattr(Path, "read_bytes", forbidden)
    assert embed_images_to_pdf([source], out) == 1
    assert _pdf_pages(out) == 1


def test_multi_frame_gif_streams_each_frame_to_pdf(tmp_path):
    source = _gif(tmp_path / "anim.gif", frames=3)
    out = tmp_path / "out.pdf"

    assert embed_images_to_pdf([source], out) == 3
    assert _pdf_pages(out) == 3


def test_multi_frame_limit_still_enforced(tmp_path):
    from convert_tool.domain.exceptions import ConversionError

    source = _gif(tmp_path / "anim.gif", frames=3)
    with pytest.raises(ConversionError, match="超过单次导出上限"):
        embed_images_to_pdf([source], tmp_path / "out.pdf", max_frames=2)


def test_empty_sources_rejected(tmp_path):
    from convert_tool.domain.exceptions import ConversionError

    with pytest.raises(ConversionError, match="没有可导出的帧"):
        embed_images_to_pdf([], tmp_path / "out.pdf")


def test_converter_still_produces_pdf(tmp_path):
    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters.contracts import ConversionContext

    source = _png(tmp_path / "a.png")
    out = tmp_path / "a.pdf"
    context = ConversionContext(ConversionKey(FileFormat("png"), FileFormat("pdf")), source, out)

    assert ImageToPdfConverter().convert(context) is None
    assert _pdf_pages(out) == 1


def test_dpi_of_falls_back_on_malformed_metadata():
    assert _dpi_of(SimpleNamespace(info={"dpi": ("bad", None)})) == (DEFAULT_DPI, DEFAULT_DPI)
    assert _dpi_of(SimpleNamespace(info={"dpi": (300, "oops")})) == (DEFAULT_DPI, DEFAULT_DPI)
    assert _dpi_of(SimpleNamespace(info={"dpi": None})) == (DEFAULT_DPI, DEFAULT_DPI)
    assert _dpi_of(SimpleNamespace(info={"dpi": 300})) == (300.0, 300.0)
    assert _dpi_of(SimpleNamespace(info={"dpi": (300, 144)})) == (300.0, 144.0)
    assert _dpi_of(SimpleNamespace(info={"dpi": (2, 300)})) == (DEFAULT_DPI, 300.0)
