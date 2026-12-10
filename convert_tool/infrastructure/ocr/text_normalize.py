"""OCR 文本后处理：归一化 WinRT 系统性误读的数字与标点。

Windows Media OCR 会把 `3.5` 切成多个 word，再用空格拼成 `3 ． 5`；
中文语境下小数点还会被读成全角逗号 `4 ， 2`。这类误读是确定性的，
可用纯文本规则还原，无需重跑 OCR 或引入模型。

规则保守：只处理「数字 + 空白 + 全角点/全角逗号 + 空白 + 数字」。
- 半角 `.` / `,` 不动：英文句点与千分位在自然文本中合法，误伤代价高
- 中文句号 `。` 不动：它是合法句读
- 行首/行尾、无空格紧贴的 `3.5` 不动：本就正确
"""

from __future__ import annotations

import re

# 全角点 U+FF0E / 全角逗号 U+FF0C，两侧至少一个空白，前后各一个数字
_DECIMAL_READ_ERROR = re.compile(r"(?<=\d)[ \t]+[．，][ \t]+(?=\d)")


def normalize_decimal_reads(text: str) -> str:
    """把 OCR 的「数字 空格 全角点/逗号 空格 数字」还原为半角小数点。

    >>> normalize_decimal_reads("3 ． 5")
    '3.5'
    >>> normalize_decimal_reads("4 ， 2")
    '4.2'
    >>> normalize_decimal_reads("3.5")
    '3.5'
    >>> normalize_decimal_reads("版本 3 。 5 节")
    '版本 3 。 5 节'
    """
    return _DECIMAL_READ_ERROR.sub(".", text)
