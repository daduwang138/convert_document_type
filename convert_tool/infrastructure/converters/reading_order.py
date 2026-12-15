"""零依赖的栏级阅读顺序排序。

PDF 的 block 顺序常按内容生成顺序而非阅读顺序交错排列（尤其双栏排版）。
这里用 x 投影找栏间隙，再做「跨栏元素 → 逐栏内按 y 排序」的两阶段排序。
检测不到明确栏结构时退化为原来的 (y, x) 排序，避免误伤单栏文档。
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

# 栏间隙至少占页宽的这个比例才认定为分栏。
_MIN_GAP_RATIO = 0.05
# 宽度超过页宽这个比例的 block 视为跨栏元素（标题、页脚、宽表格）。
_FULL_WIDTH_RATIO = 0.5


def _bbox(block: dict[str, Any]) -> tuple[float, float, float, float]:
    box = block["bbox"]
    return (float(box[0]), float(box[1]), float(box[2]), float(box[3]))


def _y_x_key(block: dict[str, Any]):
    x0, y0, _, _ = _bbox(block)
    return (round(y0, 1), x0)


def _two_cluster_centers(values: Sequence[float]) -> tuple[float, float] | None:
    """一维两簇 k-means（确定性初始化），返回两中心；样本太少返回 None。"""
    if len(values) < 4:
        return None
    ordered = sorted(values)
    low, high = ordered[0], ordered[-1]
    if high - low < 1e-6:
        return None
    left_members: list[float] = []
    right_members: list[float] = []
    for _ in range(10):
        left_members, right_members = [], []
        for value in values:
            if abs(value - low) <= abs(value - high):
                left_members.append(value)
            else:
                right_members.append(value)
        if not left_members or not right_members:
            return None
        low = sum(left_members) / len(left_members)
        high = sum(right_members) / len(right_members)
    return low, high


def looks_multi_column(blocks: Sequence[dict[str, Any]], page_width: float) -> bool:
    """用元素左边缘的 x 双峰判断是否双栏。

    传入 block 或 line 级元素均可。line 级更可靠：PyMuPDF 常把同一行的左右栏
    合并成一个 block（x0 都相同），此时 block 级无双峰，line 级仍明显分叉。
    同时比 `detect_columns` 的全局 x 区间合并更稳——跨栏标题/图表会把两栏
    x 区间桥接成一块，而左边缘的分布仍是双峰。
    """
    if len(blocks) < 4 or page_width <= 0:
        return False
    xs = [_bbox(block)[0] for block in blocks if _bbox(block)[2] - _bbox(block)[0] > 20]
    if len(xs) < 4:
        return False
    centers = _two_cluster_centers(xs)
    if centers is None:
        return False
    low, high = centers
    if high - low <= page_width * 0.25:
        return False
    near = sum(1 for value in xs if abs(value - low) <= abs(value - high))
    far = len(xs) - near
    return min(near, far) >= len(xs) * 0.2


def detect_columns(
    blocks: Sequence[dict[str, Any]], page_width: float
) -> list[tuple[float, float]] | None:
    """用合并后的 x 区间找显著间隙；返回栏边界，检测不到返回 None。"""
    if len(blocks) < 4 or page_width <= 0:
        return None
    spans = sorted((_bbox(block)[0], _bbox(block)[2]) for block in blocks)
    merged: list[tuple[float, float]] = []
    for left, right in spans:
        if merged and left <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], right))
        else:
            merged.append((left, right))
    if len(merged) < 2:
        return None

    gaps = [
        (left_end, right_start)
        for (_, left_end), (right_start, _) in zip(merged[:-1], merged[1:], strict=True)
        if right_start - left_end >= page_width * _MIN_GAP_RATIO
    ]
    if not gaps:
        return None
    left_edge, right_edge = max(gaps, key=lambda pair: pair[1] - pair[0])
    return [(0.0, left_edge), (right_edge, page_width)]


def order_blocks(blocks: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """按阅读顺序返回文本块；单栏或结构不明确时保持 (y, x) 排序。"""
    # 传入 line 级元素时没有 type 键，默认为文本。
    items = [block for block in blocks if block.get("type", 0) == 0]
    if len(items) < 4:
        return sorted(items, key=_y_x_key)

    page_width = max(_bbox(block)[2] for block in items)
    page_height = max(_bbox(block)[3] for block in items)
    spanning = [
        block
        for block in items
        if block.get("spanning")
        or _bbox(block)[2] - _bbox(block)[0] > page_width * _FULL_WIDTH_RATIO
    ]
    narrow = [block for block in items if block not in spanning]

    columns = detect_columns(narrow, page_width)
    if columns is None:
        # 栏间距常只有 10–20 pt（远小于页宽的 5%），x 区间法会漏判；
        # 此时用左边缘双峰兜底，按两簇中心的中点切分。单栏文档左边缘成单峰，不会误切。
        if not looks_multi_column(narrow, page_width):
            return sorted(items, key=_y_x_key)
        centers = _two_cluster_centers(
            [_bbox(block)[0] for block in narrow if _bbox(block)[2] - _bbox(block)[0] > 20]
        )
        if centers is None:
            return sorted(items, key=_y_x_key)
        divider = (centers[0] + centers[1]) / 2
        columns = [(0.0, divider), (divider, page_width)]

    groups: list[list[dict[str, Any]]] = [[] for _ in columns]
    for block in narrow:
        x0, _, x1, _ = _bbox(block)
        center = (x0 + x1) / 2
        for index, (left, right) in enumerate(columns):
            if left <= center <= right:
                groups[index].append(block)
                break
        else:
            groups[0].append(block)

    # 跨栏元素：上半页按标题处理（排最前），下半页按页脚处理（排最后）。
    top = sorted(
        [block for block in spanning if _bbox(block)[1] < page_height * 0.5],
        key=_y_x_key,
    )
    bottom = sorted(
        [block for block in spanning if _bbox(block)[1] >= page_height * 0.5],
        key=_y_x_key,
    )

    ordered = list(top)
    for group in groups:
        ordered.extend(sorted(group, key=_y_x_key))
    ordered.extend(bottom)
    return ordered
