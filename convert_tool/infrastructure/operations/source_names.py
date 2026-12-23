"""操作执行期的原始文件名上下文。

存储层按内容哈希落盘，操作 handler 只拿到存储路径；用户可见的报告、台账、
分类清单、书签和错误提示必须显示上传时的原名，不能泄漏内部 blob 文件名。
"""

from __future__ import annotations

from collections.abc import Iterable
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

_SOURCE_NAMES: ContextVar[dict[str, str] | None] = ContextVar(
    "operation_source_names", default=None
)


def _path_keys(path: Path) -> tuple[str, str]:
    raw = str(path)
    try:
        resolved = str(path.resolve())
    except OSError:
        resolved = raw
    return raw, resolved


@contextmanager
def bind_source_names(pairs: Iterable[tuple[Path, str]]):
    """在一次操作执行期间绑定 存储路径 → 原始文件名。"""
    mapping: dict[str, str] = {}
    for path, name in pairs:
        for key in _path_keys(path):
            mapping[key] = name
    token = _SOURCE_NAMES.set(mapping)
    try:
        yield
    finally:
        _SOURCE_NAMES.reset(token)


def source_display_name(path: Path) -> str:
    """返回用户可辨识的原文件名；未绑定时退回路径自身文件名。"""
    mapping = _SOURCE_NAMES.get()
    if mapping:
        for key in _path_keys(path):
            name = mapping.get(key)
            if name:
                return name
    return path.name
