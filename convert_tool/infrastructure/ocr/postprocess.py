"""OCR 文本后处理：中文标点还原、签署行合并、校验失败标记。

OCR 常输出半角标点（`,` `:` `(`）而中文原文是全角（`，` `：` `（`），按字符比对
会被算成错误。这里只做**有把握的还原**：行内含中文才生效，且排除数字上下文
（时间 `12:30`、小数、版本号），避免把英文/代码语境改坏。

手写签名常被识别成独立一行且排在标签之前（"张卫龙" 在 "承诺人（签字）：" 之前），
按「标签行以冒号结尾且其后无内容 + 前一行是短中文名」的模式合并回去。
"""

from __future__ import annotations

import re
from dataclasses import replace

_CJK = re.compile(r"[\u4e00-\u9fff]")
# 数字之间的冒号（时间/比例）保持半角。
_DIGIT_COLON = re.compile(r"(?<=\d):(?=\d)")
# 纯中文短名（手写签名常见）。
_SHORT_NAME = re.compile(r"^[一-鿿]{2,4}$")
# 标签行：以冒号结尾且其后无内容（标签本身可含空格与括号，如「承诺人（签字）：」）。
_EMPTY_LABEL = re.compile(r"^[^:：]{1,20}[:：]\s*$")
# 手写日期里的横线常被识成下划线：仅在「年…月…日」日期行内删除下划线。
_DATE_CONTEXT = re.compile(r"年.*月.*日")


def normalize_chinese_punctuation(text: str) -> str:
    """中文语境下把半角标点还原为全角；数字上下文保持原样。"""
    if not _CJK.search(text):
        return text
    result = _DIGIT_COLON.sub("\x00", text)
    for half, full in (
        (",", "，"),
        (";", "；"),
        (":", "："),
        ("?", "？"),
        ("!", "！"),
        ("(", "（"),
        (")", "）"),
    ):
        result = result.replace(half, full)
    return result.replace("\x00", ":")


def _normalize_line(line):
    text = line.text
    normalized = normalize_chinese_punctuation(text)
    if _DATE_CONTEXT.search(normalized):
        normalized = normalized.replace("_", "")
    if normalized == text:
        return line
    return replace(line, text=normalized)


def merge_signature_lines(lines):
    """把「短名行 + 标签行」合并成「标签：名字」。"""
    result = list(lines)
    index = 1
    while index < len(result):
        label = result[index]
        previous = result[index - 1]
        if (
            previous.text.strip()
            and _SHORT_NAME.match(previous.text.strip())
            and _EMPTY_LABEL.match(label.text.strip())
        ):
            merged = replace(label, text=f"{label.text.strip()}{previous.text.strip()}")
            result[index - 1 : index + 1] = [merged]
            index = max(index - 1, 1)
            continue
        index += 1
    return tuple(result)


def apply(lines):
    """完整后处理链：标点还原 → 签署行合并。"""
    normalized = tuple(_normalize_line(line) for line in lines)
    return merge_signature_lines(normalized)
