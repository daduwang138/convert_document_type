"""拍照件梯形矫正：只对显著斜拍生效，正立页面与白底扫描件不动。"""

from __future__ import annotations

import io

import numpy as np
import pytest
from PIL import Image

from convert_tool.infrastructure.ocr.perspective import (
    correct_perspective,
    detect_page_quad,
)

cv2 = pytest.importorskip("cv2")


def _page_image(width: int = 640, height: int = 900) -> Image.Image:
    """整幅白纸 + 若干深色文字行的合成「扫描页」。"""
    from PIL import ImageDraw

    page = Image.new("RGB", (width, height), (252, 252, 250))
    draw = ImageDraw.Draw(page)
    for row in range(8):
        y = int(height * (0.12 + row * 0.09))
        draw.rectangle([int(width * 0.12), y, int(width * 0.88), y + 10], fill=(30, 30, 30))
    return page


def _photo_of(image: Image.Image) -> tuple[bytes, np.ndarray]:
    """把正立页面「斜着拍」到深灰桌面上，返回（PNG 字节, 页面四边形）。"""
    array = np.array(image)
    height, width = array.shape[:2]
    src = np.array(
        [[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]], dtype=np.float32
    )
    dst = np.array(
        [
            [width * 0.20, height * 0.06],
            [width * 0.80, height * 0.14],
            [width * 0.86, height * 0.90],
            [width * 0.10, height * 0.84],
        ],
        dtype=np.float32,
    )
    matrix = cv2.getPerspectiveTransform(src, dst)
    # 先放大画布，让桌面留出边距：白纸只占四边形区域，四角外侧是深灰桌面。
    canvas = (max(width, int(dst[:, 0].max()) + width // 8), int(dst[:, 1].max()) + height // 8)
    warped = cv2.warpPerspective(
        array,
        matrix,
        canvas,
        flags=cv2.INTER_LINEAR,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(70, 72, 78),
    )
    buffer = io.BytesIO()
    Image.fromarray(warped).save(buffer, format="PNG")
    return buffer.getvalue(), dst


def _ink_ratio(image: Image.Image) -> float:
    array = np.array(image.convert("L"))
    return float((array < 120).sum()) / array.size


def test_skewed_photo_is_detected_and_warped_to_rectangle() -> None:
    photo, quad = _photo_of(_page_image())
    array = np.array(Image.open(io.BytesIO(photo)).convert("RGB"))
    detected = detect_page_quad(array)
    assert detected is not None
    assert np.allclose(detected, quad, atol=6.0)

    corrected, applied = correct_perspective(photo)
    assert applied is True

    fixed = Image.open(io.BytesIO(corrected))
    reference = _page_image()
    # 矫正后宽高比回到原页面附近（±6%），而不是斜拍时的整幅照片比例。
    assert fixed.width / fixed.height == pytest.approx(reference.width / reference.height, rel=0.06)
    # 文字行仍在，且不再被切碎成更少的墨迹。
    assert _ink_ratio(fixed) >= _ink_ratio(reference) * 0.8


def test_upright_native_page_is_left_untouched() -> None:
    photo = _page_image()
    buffer = io.BytesIO()
    photo.save(buffer, format="PNG")
    corrected, applied = correct_perspective(buffer.getvalue())
    assert applied is False
    assert corrected == buffer.getvalue()


def test_white_scan_without_dark_surround_is_not_warped() -> None:
    page = Image.new("RGB", (700, 980), (255, 255, 255))
    from PIL import ImageDraw

    draw = ImageDraw.Draw(page)
    for row in range(10):
        y = 80 + row * 80
        draw.rectangle([80, y, 620, y + 12], fill=(20, 20, 20))
    buffer = io.BytesIO()
    page.save(buffer, format="PNG")
    _, applied = correct_perspective(buffer.getvalue())
    assert applied is False


def test_broken_bytes_are_returned_unchanged() -> None:
    raw = b"not-an-image"
    corrected, applied = correct_perspective(raw)
    assert corrected == raw
    assert applied is False


def test_engine_notice_includes_perspective_when_corrected(monkeypatch) -> None:
    from convert_tool.infrastructure.ocr import engines as ocr_engines

    photo, _quad = _photo_of(_page_image())

    class FakeLine:
        def __init__(self, text: str) -> None:
            self.text = text
            self.bbox = (0.0, 0.0, 10.0, 10.0)
            self.confidence = 0.95

    engine = ocr_engines.RapidOcrEngine(workers=1)
    monkeypatch.setattr(ocr_engines, "render_page", lambda *_args, **_kwargs: photo)
    monkeypatch.setattr(
        ocr_engines,
        "_rapidocr_lines",
        lambda _engine, _image: [FakeLine("斜拍矫正后的正文")],
    )
    monkeypatch.setattr(ocr_engines, "_recover_ids", lambda lines, _array, _engine: tuple(lines))

    page = engine._recognize_page(__import__("pathlib").Path("x.pdf"), 0, object())
    assert any("梯形矫正" in notice for notice in page.notices)
    assert page.lines == ("斜拍矫正后的正文",)
