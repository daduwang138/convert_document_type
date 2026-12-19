"""曲面弯曲/书脊卷曲矫正：弯曲页拉直，直页/倾斜页/残损输入不动。"""

from __future__ import annotations

import io

import numpy as np
import pytest
from PIL import Image, ImageDraw

from convert_tool.infrastructure.ocr.curvature import (
    correct_curvature,
    estimate_curvature,
)

cv2 = pytest.importorskip("cv2")


def _text_page(width: int = 640, height: int = 900) -> Image.Image:
    """由短横条组成的合成文本页，便于计算每行墨迹的纵向离散度。"""
    page = Image.new("RGB", (width, height), (250, 250, 248))
    draw = ImageDraw.Draw(page)
    for row in range(10):
        y = 90 + row * 72
        for segment in range(32):
            if (segment + row) % 3 == 0:
                continue
            x = 60 + segment * 16
            draw.rectangle([x, y, x + 9, y + 12], fill=(25, 25, 25))
    return page


def _warp(array: np.ndarray, curve: np.ndarray) -> np.ndarray:
    height, width = array.shape[:2]
    columns = np.arange(width, dtype=np.float32)
    map_x, map_y = np.meshgrid(columns, np.arange(height, dtype=np.float32))
    return cv2.remap(
        array,
        map_x,
        map_y + curve[None, :],
        cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_REPLICATE,
    )


def _line_spread(array: np.ndarray) -> float:
    """各文字行的逐列墨迹 y 质心方差均值；行越直越小。"""
    gray = cv2.cvtColor(array, cv2.COLOR_RGB2GRAY)
    ink = gray < 120
    height = array.shape[0]
    spreads: list[float] = []
    for row in range(10):
        top = int((90 + row * 72 - 30) * height / 900)
        bottom = int((90 + row * 72 + 45) * height / 900)
        band = ink[top:bottom]
        centers: list[float] = []
        for column in range(band.shape[1]):
            ys = np.where(band[:, column])[0]
            if ys.size:
                centers.append(float(ys.mean()))
        if centers:
            spreads.append(float(np.var(centers)))
    return float(np.mean(spreads)) if spreads else 0.0


def _png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def test_curved_page_is_detected_and_dewarped() -> None:
    page = _text_page()
    original = np.array(page)
    width = page.width
    curve = (26.0 * np.sin(np.pi * np.arange(width) / (width - 1))).astype(np.float32)
    warped = _warp(original, curve)
    assert estimate_curvature(warped) is not None

    corrected, applied = correct_curvature(_png(Image.fromarray(warped)))
    assert applied is True
    fixed = Image.open(io.BytesIO(corrected))
    assert fixed.size == page.size
    fixed_array = np.array(fixed)
    before = _line_spread(warped)
    after = _line_spread(fixed_array)
    assert before > 1.0
    assert after < before * 0.2
    ink_before = float((cv2.cvtColor(warped, cv2.COLOR_RGB2GRAY) < 120).mean())
    ink_after = float((cv2.cvtColor(fixed_array, cv2.COLOR_RGB2GRAY) < 120).mean())
    assert ink_after >= ink_before * 0.7


def test_straight_page_is_left_untouched() -> None:
    raw = _png(_text_page())
    corrected, applied = correct_curvature(raw)
    assert applied is False
    assert corrected == raw


def test_linear_tilt_is_not_treated_as_curvature() -> None:
    page = _text_page()
    original = np.array(page)
    width = page.width
    curve = np.linspace(-18.0, 18.0, width, dtype=np.float32)
    tilted = _warp(original, curve)
    assert estimate_curvature(tilted) is None
    _corrected, applied = correct_curvature(_png(Image.fromarray(tilted)))
    assert applied is False


def test_sparse_text_page_is_not_warped() -> None:
    page = Image.new("RGB", (640, 900), (255, 255, 255))
    draw = ImageDraw.Draw(page)
    for row in range(2):
        draw.rectangle([80, 120 + row * 180, 540, 138 + row * 180], fill=(20, 20, 20))
    raw = _png(page)
    corrected, applied = correct_curvature(raw)
    assert applied is False
    assert corrected == raw


def test_broken_bytes_are_returned_unchanged() -> None:
    raw = b"not-an-image"
    corrected, applied = correct_curvature(raw)
    assert applied is False
    assert corrected == raw


def test_engine_notice_includes_curvature_when_corrected(monkeypatch) -> None:
    from convert_tool.infrastructure.ocr import curvature as curvature_module
    from convert_tool.infrastructure.ocr import engines as ocr_engines
    from convert_tool.infrastructure.ocr import perspective as perspective_module

    raw = _png(_text_page())

    class FakeLine:
        def __init__(self, text: str) -> None:
            self.text = text
            self.bbox = (0.0, 0.0, 10.0, 10.0)
            self.confidence = 0.95

    engine = ocr_engines.RapidOcrEngine(workers=1)
    monkeypatch.setattr(ocr_engines, "render_page", lambda *_args, **_kwargs: raw)
    monkeypatch.setattr(perspective_module, "correct_perspective", lambda image: (image, False))
    monkeypatch.setattr(curvature_module, "correct_curvature", lambda image: (image, True))
    monkeypatch.setattr(
        ocr_engines,
        "_rapidocr_lines",
        lambda _engine, _image: [FakeLine("弯曲矫正后的正文")],
    )
    monkeypatch.setattr(ocr_engines, "_recover_ids", lambda lines, _array, _engine: tuple(lines))

    page = engine._recognize_page(__import__("pathlib").Path("x.pdf"), 0, object())
    assert any("书脊卷曲" in notice for notice in page.notices)
    assert page.lines == ("弯曲矫正后的正文",)
