"""OCR 数字误读归一化的规则与边界测试。"""

from __future__ import annotations

import pytest

from convert_tool.infrastructure.ocr.text_normalize import normalize_decimal_reads


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("3 ． 5", "3.5"),
        ("4 ， 2", "4.2"),
        ("3  ．  5", "3.5"),
        ("3\t．\t5", "3.5"),
        ("Price 4 ． 2 total", "Price 4.2 total"),
        ("3.5", "3.5"),
        ("3 ．5", "3 ．5"),
        ("3． 5", "3． 5"),
        ("版本 3 。 5 节", "版本 3 。 5 节"),
        ("1, 000", "1, 000"),
        ("3 . 5", "3 . 5"),
        ("", ""),
    ],
)
def test_normalize_decimal_reads(raw, expected):
    assert normalize_decimal_reads(raw) == expected


def test_normalize_is_idempotent():
    once = normalize_decimal_reads("3 ． 5")
    assert normalize_decimal_reads(once) == once


def test_windows_ocr_applies_normalization():
    """Windows OCR 的行文本应经过归一化；公式识别链路不受影响。"""
    from convert_tool.infrastructure.ocr.windows_engine import WindowsMediaOcrEngine

    engine = WindowsMediaOcrEngine()
    if not engine.status.available:
        pytest.skip("Windows OCR 不可用")

    class FakeWord:
        def __init__(self, text, x):
            self.text = text
            self.bounding_rect = type("R", (), {"x": x, "y": 0.0, "width": 10.0, "height": 10.0})()

    class FakeLine:
        def __init__(self, words):
            self.words = words

    class FakeResult:
        lines = [FakeLine([FakeWord("3", 0.0), FakeWord("．", 20.0), FakeWord("5", 40.0)])]

    lines = engine._lines_from_result(FakeResult())
    assert lines[0].text == "3.5"
    assert lines[0].bbox is not None
