"""身份证号校验与恢复：只采纳校验通过的候选，绝不把对的改错。"""

from __future__ import annotations

import numpy as np

from convert_tool.domain.value_objects import OcrLine
from convert_tool.infrastructure.ocr.digits import (
    ids_in,
    recover_lines,
    replace_number,
    validate_id_card,
)


def test_validate_id_card_accepts_valid_and_rejects_invalid():
    assert validate_id_card("370521199009101216")
    assert not validate_id_card("310521199009101216")  # 7→1 误识
    assert not validate_id_card("12345")  # 长度不足
    assert not validate_id_card("")


def test_ids_in_handles_spaces_inserted_by_ocr():
    text = "本人,身份证号: 310521 199009 101216 ,本人"
    assert ids_in(text) == ["310521199009101216"]


def test_replace_number_restores_number_with_spaces():
    text = "身份证号: 310521 199009 101216 ,本人"
    result = replace_number(text, "310521199009101216", "370521199009101216")
    assert "370521199009101216" in result
    assert "310521" not in result


def test_recover_lines_fixes_invalid_id_when_variant_validates():
    image = np.full((200, 800, 3), 255, dtype=np.uint8)
    line = OcrLine(
        text="身份证号: 310521 199009 101216",
        bbox=(10.0, 10.0, 700.0, 60.0),
        confidence=0.86,
    )

    def fake_ocr(_variant):
        return ["身份证号: 370521199009101216"]

    lines, corrected = recover_lines([line], image, fake_ocr)

    assert corrected == 1
    assert "370521199009101216" in lines[0].text


def test_recover_lines_keeps_number_when_no_variant_validates():
    image = np.full((200, 800, 3), 255, dtype=np.uint8)
    line = OcrLine(text="身份证号: 310521 199009 101216", bbox=(10.0, 10.0, 700.0, 60.0))

    lines, corrected = recover_lines([line], image, lambda _variant: ["仍是乱码 0000"])

    assert corrected == 0
    assert lines[0].text == line.text


def test_recover_lines_ignores_already_valid_number():
    """数字已正确时不触发重识别（只可能做格式清理）。"""
    image = np.full((200, 800, 3), 255, dtype=np.uint8)
    line = OcrLine(text="身份证号: 370521199009101216", bbox=(10.0, 10.0, 700.0, 60.0))

    def should_not_be_called(_variant):
        raise AssertionError("合法号码不应触发重识别")

    lines, _ = recover_lines([line], image, should_not_be_called)

    assert "370521199009101216" in lines[0].text
