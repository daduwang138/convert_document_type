"""操作参数解析助手：字符串参数袋的统一取值、整数钳位与页码表达式解析。

各操作处理模块共用；后续参数类型化（值对象）时以此为迁移起点。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from convert_tool.domain.exceptions import InvalidOperationInputError


def _param(params: Mapping[str, str], name: str, default: str) -> str:
    return (params.get(name) or default).strip()


def _int_param(params: Mapping[str, str], name: str, default: int, low: int, high: int) -> int:
    raw = _param(params, name, str(default))
    try:
        value = int(raw)
    except ValueError as error:
        raise InvalidOperationInputError(f"{name} 必须是整数，收到 {raw!r}") from error
    if not low <= value <= high:
        raise InvalidOperationInputError(f"{name} 必须在 {low}–{high} 之间，收到 {value}")
    return value


def _parse_page_selection(expression: str, total: int) -> list[int]:
    """解析 1-based 页码表达式（如 1-3,5 / 2- / -3），返回 0-based 有序去重列表。"""
    if not expression.strip():
        raise InvalidOperationInputError("需要 pages 参数，例如 1-3,5")
    if total <= 0:
        raise InvalidOperationInputError("PDF 中没有可编辑的页面")
    selected: list[int] = []
    for chunk in expression.split(","):
        item = chunk.strip()
        if not item:
            continue
        if "-" in item:
            left, _, right = item.partition("-")
            start = int(left) if left.strip() else 1
            end = int(right) if right.strip() else total
        else:
            start = end = int(item)
        if start < 1 or end > total or start > end:
            raise InvalidOperationInputError(f"页码 {item} 超出范围 1-{total} 或起止颠倒")
        selected.extend(range(start - 1, end))
    if not selected:
        raise InvalidOperationInputError("pages 未选中任何页面")
    deduped: list[int] = []
    for index in selected:
        if index not in deduped:
            deduped.append(index)
    return deduped


@dataclass(frozen=True)
class OptimizeParams:
    """pdf_optimize 的类型化参数：入口一次性解析校验，内部助手只读字段。

    D2 参数类型化试点：字符串参数袋在边界处转为冻结值对象，
    其余操作家族后续按同一模式渐进迁移。
    """

    mode: str = "basic"
    level: str = "medium"
    threshold: int = 180

    @classmethod
    def from_mapping(cls, params: Mapping[str, str]) -> OptimizeParams:
        mode = _param(params, "mode", "basic")
        if mode not in ("basic", "strong", "pdfa", "enhance"):
            raise InvalidOperationInputError("mode 只能是 basic / strong / pdfa / enhance")
        level = _param(params, "level", "medium")
        if level not in ("low", "medium", "high"):
            raise InvalidOperationInputError("level 只能是 low / medium / high")
        threshold = _int_param(params, "threshold", 180, 0, 255)
        return cls(mode=mode, level=level, threshold=threshold)
