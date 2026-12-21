"""CSV/Excel 文本的公式注入防护：统一触发字符口径，供转换器与文档操作共用。"""

from __future__ import annotations

import json

FORMULA_TRIGGERS = ("=", "+", "-", "@", "\t", "\r")


def neutralize_text(value: object) -> str:
    """文本以公式触发字符开头时前加单引号，避免被 Excel 当作公式执行。"""
    text = str(value)
    return f"'{text}" if text.startswith(FORMULA_TRIGGERS) else text


def csv_cell(value: object) -> object:
    """CSV 单元格写出前的防护：数值保持原样，其余按文本规则中和。"""
    if value is None:
        return ""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    return neutralize_text(value)


def structured_csv_cell(value: object) -> object:
    """JSON/YAML 数据转 CSV：字典/列表先序列化成 JSON 文本再防护。"""
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    return csv_cell(value)
