"""图片密集页聚块：只处理「一页上千张图」的页，其余页与文字不受影响。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _make_mosaic_page(path: Path, tiles: int = 300) -> None:
    """做一页「拼图」：用大量小图片拼满中部区域，模拟从 PPT 贴进来的插图。"""
    pymupdf = pytest.importorskip("pymupdf")
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (16, 16), (200, 80, 40)).save(buffer, format="PNG")
    tile = buffer.getvalue()

    document = pymupdf.open()
    page = document.new_page(width=600, height=800)
    page.insert_text((40, 40), "Caption line above the figure", fontsize=12)
    columns = 20
    for index in range(tiles):
        row, column = divmod(index, columns)
        rect = pymupdf.Rect(40 + column * 26, 80 + row * 26, 64 + column * 26, 104 + row * 26)
        page.insert_image(rect, stream=tile)
    page.insert_text((40, 700), "Body text below the figure", fontsize=11)
    document.save(str(path))
    document.close()


def test_flatten_collapses_dense_image_page(tmp_path):
    pymupdf = pytest.importorskip("pymupdf")

    from convert_tool.infrastructure.converters.image_flatten import flatten_images

    source = tmp_path / "mosaic.pdf"
    _make_mosaic_page(source, tiles=300)

    before = pymupdf.open(str(source))
    assert len(before[0].get_images(full=True)) >= 300
    before.close()

    flattened = flatten_images(source)
    assert flattened is not None and flattened.exists()

    after = pymupdf.open(str(flattened))
    try:
        assert len(after[0].get_images(full=True)) < 60
        # 聚块外的文字仍可提取（图注与正文不能被烘成图片）
        text = after[0].get_text()
        assert "Caption line above the figure" in text
        assert "Body text below the figure" in text
        # 页面尺寸不变
        assert abs(after[0].rect.width - 600) < 1
    finally:
        after.close()


def test_flatten_skips_ordinary_documents(tmp_path):
    pymupdf = pytest.importorskip("pymupdf")

    from convert_tool.infrastructure.converters.image_flatten import flatten_images

    source = tmp_path / "plain.pdf"
    document = pymupdf.open()
    for index in range(3):
        page = document.new_page()
        page.insert_text((72, 72), f"Page {index + 1} body text", fontsize=12)
    document.save(str(source))
    document.close()

    assert flatten_images(source) is None


def test_flatten_respects_custom_threshold(tmp_path):
    pytest.importorskip("pymupdf")

    from convert_tool.infrastructure.converters.image_flatten import flatten_images

    source = tmp_path / "few.pdf"
    _make_mosaic_page(source, tiles=200)
    assert flatten_images(source, min_images=1000) is None


def test_preprocess_output_stays_inside_caller_directory(tmp_path, monkeypatch):
    """预处理产物必须落在调用方给的临时目录内，随转换结束一起清理，不泄漏到系统临时目录。"""
    pytest.importorskip("pymupdf")

    from convert_tool.infrastructure.converters import image_flatten, vector_raster
    from convert_tool.infrastructure.converters.pdf import PdfToDocxConverter

    source = tmp_path / "mosaic.pdf"
    _make_mosaic_page(source, tiles=300)

    def fake_rasterize(path, *, output_dir=None):
        target = output_dir / "rasterized.pdf"
        target.write_bytes(path.read_bytes())
        return target

    monkeypatch.setattr(vector_raster, "rasterize_vector_groups", fake_rasterize)
    monkeypatch.setattr(image_flatten, "flatten_images", lambda *_a, **_k: None)
    preprocess = tmp_path / "preprocess"
    preprocess.mkdir()

    result = PdfToDocxConverter._rasterized_source(source, preprocess)
    assert result == preprocess / "rasterized.pdf"
    assert result.exists()

    flattened_dir = tmp_path / "flatten-out"
    flattened_dir.mkdir()
    monkeypatch.undo()
    flattened = image_flatten.flatten_images(source, output_dir=flattened_dir)
    assert flattened is not None and flattened == flattened_dir / "flattened.pdf"
    assert flattened.exists()
