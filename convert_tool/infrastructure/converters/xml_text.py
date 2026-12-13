"""XML 非法字符清理：PDF 文本层里会夹 NUL / 控制符，写进 DOCX/PPTX 直接崩。

真实样本：`公开-arxiv_math_ph_01.pdf` 正文含 7 个 `\\x00`、1 个 `\\x01`/`\\x02`/`\\x03`、
`\\x12`/`\\x13` 各 1 个（排版软件写的私用码位泄漏）。python-docx 走 lxml，写入文本时抛
``ValueError: All strings must be XML compatible: Unicode or ASCII, no NULL bytes or
control characters``，整份文档转换失败——用户看到的是「转不了」，不是「有几个乱码」。

XML 1.0 允许的字符是 ``#x9`` ``#xA`` ``#xD``、``#x20–#xD7FF``、``#xE000–#xFFFD``、
``#x10000–#x10FFFF``；其余一律剔除（`\\t`/`\\n`/`\\r` 保留）。
"""

from __future__ import annotations

import re

# 除 \t \n \r 以外的 C0 控制符、代理区、U+FFFE/U+FFFF。
_ILLEGAL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def xml_safe(text: str) -> str:
    """去掉 XML 不接受的字符；无非法字符时原样返回。"""
    if not text:
        return text
    return _ILLEGAL.sub("", text)


def xml_safe_cells(row) -> list[str]:
    """一行单元格文本一起清理（表格写入用）。"""
    return [xml_safe(value) for value in row]
