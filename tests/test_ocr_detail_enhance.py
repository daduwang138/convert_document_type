from __future__ import annotations

import io

from PIL import Image

from convert_tool.domain.value_objects import OcrLine
from convert_tool.infrastructure.ocr import enhance
from convert_tool.infrastructure.ocr.engines import RapidOcrEngine


def _png(size: tuple[int, int]) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, "white").save(buffer, format="PNG")
    return buffer.getvalue()


def test_small_cell_image_uses_bounded_upscale_factor():
    factor = enhance.small_upscale_factor((120, 28))
    assert 2 <= factor <= 4

    enlarged, actual = enhance.prepare_small_image(_png((120, 28)))
    assert actual == factor
    with Image.open(io.BytesIO(enlarged)) as image:
        assert image.size == (120 * factor, 28 * factor)


def test_large_image_is_not_upscaled_by_default():
    assert enhance.prepare_small_image(_png((1800, 220)))[1] == 1
    assert enhance.retry_upscale_factor(_png((3000, 400))) == 1


def test_scale_line_boxes_maps_coordinates_back_to_original():
    lines = (OcrLine("数据", (30.0, 12.0, 90.0, 36.0), 0.99),)
    scaled = enhance.scale_line_boxes(lines, 3)
    assert scaled[0].bbox == (10.0, 4.0, 30.0, 12.0)
    assert scaled[0].text == "数据"


def test_rapid_boxes_upscale_small_image_and_restore_boxes(monkeypatch):
    calls: list[tuple[int, int]] = []

    def fake_recognize(_engine, image):
        height, width = image.shape[:2]
        calls.append((width, height))
        return (OcrLine("数据", (0, 0, width, height), 1.0),)

    monkeypatch.setattr("convert_tool.infrastructure.ocr.engines.rapidocr_engine", lambda: object())
    monkeypatch.setattr("convert_tool.infrastructure.ocr.engines._rapidocr_lines", fake_recognize)

    result = RapidOcrEngine().recognize_image_boxes(_png((40, 20)))

    assert len(calls) == 1
    assert calls[0] == (160, 80)
    assert result[0].bbox == (0.0, 0.0, 40.0, 20.0)


def test_rapid_boxes_retries_low_confidence_and_chooses_better(monkeypatch):
    calls: list[tuple[int, int]] = []

    def fake_recognize(_engine, image):
        height, width = image.shape[:2]
        calls.append((width, height))
        if len(calls) == 1:
            return (OcrLine("残缺", (0, 0, width, height), 0.4),)
        return (OcrLine("完整文本", (0, 0, width, height), 0.98),)

    monkeypatch.setattr("convert_tool.infrastructure.ocr.engines.rapidocr_engine", lambda: object())
    monkeypatch.setattr("convert_tool.infrastructure.ocr.engines._rapidocr_lines", fake_recognize)

    result = RapidOcrEngine().recognize_image_boxes(_png((500, 160)))

    assert calls == [(500, 160), (1000, 320)]
    assert [line.text for line in result] == ["完整文本"]
    assert result[0].bbox == (0.0, 0.0, 500.0, 160.0)
