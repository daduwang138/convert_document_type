"""OCR 文本后处理：中文标点还原、签署行合并、日期横线清理。"""

from __future__ import annotations

from convert_tool.domain.value_objects import OcrLine
from convert_tool.infrastructure.ocr.postprocess import (
    apply,
    merge_signature_lines,
    normalize_chinese_punctuation,
)


def _line(text: str) -> OcrLine:
    return OcrLine(text=text, bbox=(0.0, 0.0, 100.0, 12.0))


def test_normalize_chinese_punctuation_in_chinese_context():
    assert normalize_chinese_punctuation("姓名: 张三, 年龄: 18") == "姓名： 张三， 年龄： 18"


def test_normalize_keeps_digit_colon_for_time():
    assert normalize_chinese_punctuation("拍摄时间 12:30 完成") == "拍摄时间 12:30 完成"


def test_normalize_leaves_english_text_untouched():
    assert normalize_chinese_punctuation("Mr. Smith, age: 18") == "Mr. Smith, age: 18"


def test_merge_signature_line_into_label():
    lines = (_line("张卫龙"), _line("承诺人 (签字): "))
    merged = merge_signature_lines(lines)
    assert len(merged) == 1
    assert merged[0].text == "承诺人 (签字):张卫龙"


def test_merge_keeps_unrelated_lines():
    lines = (_line("正文内容"), _line("另一段正文内容"))
    merged = merge_signature_lines(lines)
    assert len(merged) == 2


def test_apply_removes_stray_underscore_in_date_line():
    lines = (_line("日期：2026年8月_9日"),)
    result = apply(lines)
    assert result[0].text == "日期：2026年8月9日"


def test_apply_keeps_underscore_outside_date_line():
    lines = (_line("变量 my_var 的值"),)
    result = apply(lines)
    assert result[0].text == "变量 my_var 的值"
