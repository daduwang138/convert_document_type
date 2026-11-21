"""敏感信息识别：带校验位验证，降低误报（避免把订单号、金额当银行卡删掉）。"""

from __future__ import annotations

import re
from collections.abc import Iterable

# 候选模式只做粗筛，最终由校验函数决定是否命中。
_ID_CARD = re.compile(r"(?<![0-9])(\d{17}[0-9Xx]|\d{15})(?![0-9])")
_PHONE = re.compile(r"(?<![0-9])(1[3-9]\d{9})(?![0-9])")
_BANK_CARD = re.compile(r"(?<![0-9])(\d{16,19})(?![0-9])")
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")

_ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
_ID_CHECK_CODES = "10X98765432"

# 类型 → 中文名，用于报告与前端提示。
SENSITIVE_LABELS = {
    "id_card": "身份证号",
    "phone": "手机号",
    "bank_card": "银行卡号",
    "email": "邮箱",
}

DEFAULT_TYPES = ("id_card", "phone", "bank_card", "email")


def valid_id_card(value: str) -> bool:
    """18 位校验 ISO 7064:1983 MOD 11-2；15 位仅校验长度与数字。"""
    if len(value) == 15:
        return value.isdigit()
    if len(value) != 18 or not value[:17].isdigit():
        return False
    total = sum(int(digit) * weight for digit, weight in zip(value[:17], _ID_WEIGHTS, strict=True))
    return value[17].upper() == _ID_CHECK_CODES[total % 11]


def valid_bank_card(value: str) -> bool:
    """Luhn 校验：真实卡号才通过，普通长数字串会被拒绝。"""
    digits = [int(char) for char in value]
    checksum = 0
    for index, digit in enumerate(reversed(digits)):
        if index % 2 == 1:
            digit *= 2
            if digit > 9:
                digit -= 9
        checksum += digit
    return checksum % 10 == 0


_VALIDATORS = {
    "id_card": valid_id_card,
    "bank_card": valid_bank_card,
    "phone": lambda value: True,  # `1[3-9]` 前缀已足够区分
    "email": lambda value: True,
}

_PATTERNS = {
    "id_card": _ID_CARD,
    "phone": _PHONE,
    "bank_card": _BANK_CARD,
    "email": _EMAIL,
}


def parse_types(raw: str) -> tuple[str, ...]:
    """解析 types 参数（逗号分隔）；留空表示全部类型。"""
    items = tuple(item.strip() for item in raw.split(",") if item.strip())
    if not items:
        return DEFAULT_TYPES
    unknown = [item for item in items if item not in _PATTERNS]
    if unknown:
        accepted = " / ".join(_PATTERNS)
        raise ValueError(f"不支持的脱敏类型 {', '.join(unknown)}；可选：{accepted}")
    return items


def find_sensitive(text: str, types: Iterable[str]) -> list[tuple[str, str]]:
    """返回 (类型, 命中值) 列表，按出现顺序去重。"""
    found: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for kind in types:
        pattern = _PATTERNS[kind]
        validate = _VALIDATORS[kind]
        for match in pattern.finditer(text):
            value = match.group(1) if pattern.groups else match.group(0)
            if not validate(value):
                continue
            key = (kind, value)
            if key in seen:
                continue
            seen.add(key)
            found.append(key)
    return found
