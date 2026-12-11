"""可选调用参数的兼容探测。

进度回调（`on_page` / `on_progress`）是展示信息，不应成为引擎/执行器实现的
硬性要求：旧实现或自定义实现可能仍是旧签名。这里按签名探测后选择调用方式，
避免「加进度」变成破坏兼容性的改动。
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from typing import Any


def accepts_keyword(func: Callable[..., Any], name: str) -> bool:
    """判断 `func` 是否接受名为 `name` 的关键字参数（含 **kwargs 兜底）。"""
    try:
        parameters = inspect.signature(func).parameters
    except (TypeError, ValueError):  # 不可探测的实现：按支持处理
        return True
    if name in parameters:
        return True
    return any(parameter.kind is parameter.VAR_KEYWORD for parameter in parameters.values())
