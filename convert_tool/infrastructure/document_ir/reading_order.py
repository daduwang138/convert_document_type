"""任意栏数的递归横纵切分（XY-cut）阅读顺序与 Kendall τ（P1-04）。

现有 `converters/reading_order.py` 的 `order_blocks` 只支持单/双栏，且被 PDF→Word、
HTML、Markdown 和扫描件流程直接调用。本模块把分栏思想推广到任意栏数与多栏带页面
（如上半页通栏标题/图注、下半页双栏或三栏正文），供 `document_ir` 的页面分区排序使用；
**不改动**现有 `reading_order.py` 的生产行为。

核心思路（局部纵向覆盖低谷找栏沟 + 跨栏元素保护 + 递归 XY-cut）：
1. 栏沟判定不用「整页 x 区间零交集」或「左边缘 k-means 中点」（页眉居中行桥接 x 区间、
   或把左栏起点与右栏起点中点错落在左栏内部）。改为在 1pt×4pt 网格上统计每个 x 列的
   行占用率，并在候选栏沟两侧近邻框的**局部纵向重叠区间**内验证：重叠高度须 ≥ max(55pt,
   5.5 倍行高中位数)（排除单行碎片簇），重叠区间内栏沟空白率须 ≥ 78%。这样短页眉/页脚
   即使横跨栏沟也不会破坏正文栏沟检测，多长的跨栏标题/图注也能识别出来。
2. 存在栏沟时，找出跨过栏沟且两侧各深入 margin 的「跨栏元素」作为水平分隔条；中心 y 落在
   分隔条纵向区间内的窄框（如同一排刊眉左侧日期）归入该分隔条一起按视觉行 `(y, x)` 排序；
   其余窄框按所在栏带递归处理。
3. 无跨栏分隔条但有栏沟时，先从带的顶部/底部剥离与主体有明显纵向间距的孤立小组件
   （页码、短刊眉，避免其 `center_x` 略偏左而被并入左栏末尾），其余按栏沟从左到右切分，
   栏内再递归排序。
4. 同一视觉基线簇内的 PDF 字体碎片（上下标、括号、公式分段）按 `x` 从左到右排，行簇之间
   按行簇中位 `y0` 排（`visual_line_groups`），避免下标 `y0` 偏移导致行内乱序。
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence
from typing import NamedTuple

from .model import Box

_MAX_COLUMNS = 5
_ROW_H = 4.0


class _Separator(NamedTuple):
    y0: float
    y1: float
    members: list[int]


def kendall_tau(left: Sequence[int], right: Sequence[int]) -> float:
    """两个等长名次排列的 Kendall τ（无并列项；元素不足 2 个时返回 1.0）。

    `left` 与 `right` 必须是同一批元素编号（如原始下标）按各自阅读顺序给出的排列，
    或者两个同元素集合按不同顺序给出的序列：`left[i]` 与 `right[j]` 按下标对应到同一元素编号时成立。
    若传入的是「元素编号序列」，本函数按两个编号序列的位置映射计算一致/不一致对数。
    """
    if len(left) != len(right):
        raise ValueError("Kendall τ 的两个序列长度必须一致")
    size = len(left)
    if size < 2:
        return 1.0
    if sorted(left) != sorted(right):
        raise ValueError("Kendall τ 的两个序列必须包含相同的元素编号")
    position = {value: index for index, value in enumerate(right)}
    concordant = 0
    discordant = 0
    for i in range(size):
        pi = position[left[i]]
        for j in range(i + 1, size):
            if position[left[j]] > pi:
                concordant += 1
            else:
                discordant += 1
    total = concordant + discordant
    return (concordant - discordant) / total if total else 1.0


def _median_line_height(boxes: Sequence[Box]) -> float:
    hs = sorted(b.height for b in boxes if b.height < 50.0)
    return statistics.median(hs) if hs else 10.0


def _local_empty(occ: set[tuple[int, int]], gx: int, gy0: int, gy1: int) -> bool:
    n_rows = gy1 - gy0
    if n_rows <= 0:
        return False
    return sum(1 for gy in range(gy0, gy1) if (gx, gy) not in occ) >= 0.78 * n_rows


def _column_dividers(boxes: Sequence[Box], *, relaxed: bool = False) -> list[float]:
    """用局部纵向重叠区间内的覆盖低谷检测当前框集合的纵向栏沟，返回 N-1 个分界 x。

    `relaxed=True` 放宽稀疏页面（很短的双栏正文、很宽的栏沟、居中的短标题）的栏沟判定；
    默认保持 P1-04 冻结口径，避免改变 P1-07 伪真值行池顺序。
    """
    if len(boxes) < 6:
        return []
    left = min(b.x0 for b in boxes)
    right = max(b.x1 for b in boxes)
    top = min(b.y0 for b in boxes)
    bottom = max(b.y1 for b in boxes)
    span_w = right - left
    span_h = bottom - top
    if span_w < 40.0 or span_h <= 0:
        return []

    pool = [b for b in boxes if b.width <= span_w * 0.62]
    if len(pool) < 6:
        return []
    if relaxed:
        min_local_h = max(24.0, _median_line_height(pool) * 3.5)
    else:
        min_local_h = max(55.0, _median_line_height(pool) * 5.5)

    nbx = int(span_w) + 1
    nby = max(1, int(span_h / _ROW_H) + 1)
    occ: set[tuple[int, int]] = set()
    for b in pool:
        for gx in range(max(0, int(b.x0 - left)), min(nbx, int(b.x1 - left) + 1)):
            for gy in range(
                max(0, int((b.y0 - top) / _ROW_H)), min(nby, int((b.y1 - top) / _ROW_H) + 1)
            ):
                occ.add((gx, gy))

    seeds: list[int] = []
    for gx in range(nbx):
        if sum(1 for gy in range(nby) if (gx, gy) not in occ) >= 0.35 * nby:
            seeds.append(gx)

    used_x: list[float] = []
    raw_centers: list[float] = []
    for sx in seeds:
        x = left + sx
        if any(abs(x - u) < 20.0 for u in used_x):
            continue
        if relaxed:
            reach = max(55.0, span_w * 0.5)
            ln = [b for b in pool if (b.x0 + b.x1) / 2 < x and b.x1 >= x - reach]
            rn = [b for b in pool if (b.x0 + b.x1) / 2 >= x and b.x0 <= x + reach]
        else:
            ln = [b for b in pool if x - 55.0 <= b.x1 <= x + 2.0 and (b.x0 + b.x1) / 2 < x]
            rn = [b for b in pool if x - 2.0 <= b.x0 <= x + 55.0 and (b.x0 + b.x1) / 2 >= x]
        if len(ln) < 3 or len(rn) < 3:
            continue
        ly0 = max(min(b.y0 for b in ln), min(b.y0 for b in rn))
        ly1 = min(max(b.y1 for b in ln), max(b.y1 for b in rn))
        if ly1 - ly0 < min_local_h:
            continue
        gy0 = max(0, int((ly0 - top) / _ROW_H))
        gy1 = min(nby, int((ly1 - top) / _ROW_H) + 1)
        if gy1 <= gy0:
            continue
        if not _local_empty(occ, sx, gy0, gy1):
            continue
        g_l = sx
        while g_l > 0 and _local_empty(occ, g_l - 1, gy0, gy1):
            g_l -= 1
        g_r = sx + 1
        while g_r < nbx and _local_empty(occ, g_r, gy0, gy1):
            g_r += 1
        gw = g_r - g_l
        # 稀疏双栏（两栏各自很短、栏沟很宽）页面可占文本跨度的大部分；默认口径保持 35% 上限。
        cap_ratio = 0.80 if relaxed else 0.35
        if gw < 5 or gw > span_w * cap_ratio:
            continue
        gcx = left + (g_l + g_r) / 2
        if any(abs(gcx - u) < 25.0 for u in used_x):
            continue
        lx = left + g_l
        rx = left + g_r
        ln2 = [
            b
            for b in pool
            if (b.x0 + b.x1) / 2 < lx
            and (b.x0 + b.x1) / 2 >= gcx - span_w * 0.45
            and b.y1 > ly0
            and b.y0 < ly1
        ]
        rn2 = [
            b
            for b in pool
            if (b.x0 + b.x1) / 2 > rx
            and (b.x0 + b.x1) / 2 <= gcx + span_w * 0.45
            and b.y1 > ly0
            and b.y0 < ly1
        ]
        if len(ln2) < 3 or len(rn2) < 3:
            continue
        used_x.append(gcx)
        raw_centers.append(gcx)

    divs = sorted(raw_centers)
    clean: list[float] = []
    for d in divs:
        if not clean or d - clean[-1] >= 25.0:
            clean.append(d)
    return clean[: _MAX_COLUMNS - 1]


def _is_spanning(
    box: Box, dividers: Sequence[float], margin: float, *, relaxed: bool = False
) -> bool:
    """框是否明显跨过栏分界并向两侧栏内各延伸至少 margin（排除栏边轻微出头）。

    `relaxed=True` 时栏分界位于空白栏沟中央，只需越过栏沟中心很小容差即算跨栏/居中元素，
    用于稀疏双栏页面上居中的短标题（它常只比栏沟中心多出几个点）。
    """
    tol = max(2.0, margin * 0.4) if relaxed else margin
    return any(box.x0 < d - tol and box.x1 > d + tol for d in dividers)


def visual_line_groups(
    boxes: Sequence[Box], indices: Sequence[int] | None = None
) -> list[list[int]]:
    """把同一视觉基线上的碎片（上下标/括号/公式分段）归组，返回按阅读顺序排列的下标组列表。

    组内按 `x0` 从左到右，组间按组内 `y0` 中位数从上到下。
    """
    idxs = list(indices) if indices is not None else list(range(len(boxes)))
    items = sorted(idxs, key=lambda i: (boxes[i].y0, boxes[i].x0))
    clusters: list[list[int]] = []
    for i in items:
        b = boxes[i]
        placed = False
        for c in reversed(clusters[-4:]):
            ov = sum(min(boxes[j].y1, b.y1) - max(boxes[j].y0, b.y0) for j in c)
            min_h = min(min(boxes[j].y1 - boxes[j].y0 for j in c), b.height)
            if ov >= 0.55 * max(1.0, min_h) and abs(b.y0 - boxes[c[0]].y0) <= max(
                8.0, b.height * 0.8
            ):
                c.append(i)
                placed = True
                break
        if not placed:
            clusters.append([i])
    keyed = [
        (statistics.median(boxes[j].y0 for j in c), sorted(c, key=lambda i: boxes[i].x0))
        for c in clusters
    ]
    keyed.sort(key=lambda pair: pair[0])
    return [c for _, c in keyed]


def _visual_sort(indices: Sequence[int], boxes: Sequence[Box]) -> list[int]:
    out: list[int] = []
    for c in visual_line_groups(boxes, indices):
        out.extend(c)
    return out


def _peel_margin_labels(
    indices: Sequence[int], boxes: Sequence[Box]
) -> tuple[list[int], list[int], list[int]]:
    """从顶部/底部剥离与主体有明显纵向间距的小组件（页码/短刊眉），返回 (top, mid, bottom)。"""
    if len(indices) < 4:
        return [], list(indices), []
    bs = [boxes[i] for i in indices]
    span_w = max(b.x1 for b in bs) - min(b.x0 for b in bs)
    gap_min = max(8.0, _median_line_height(bs) * 1.15)
    s_ord = sorted(indices, key=lambda i: boxes[i].y0)
    comps: list[list[int]] = [[s_ord[0]]]
    cy1 = boxes[s_ord[0]].y1
    for i in s_ord[1:]:
        b = boxes[i]
        if b.y0 - cy1 >= gap_min:
            comps.append([i])
        else:
            comps[-1].append(i)
        cy1 = max(cy1, b.y1)

    def is_small(c: Sequence[int]) -> bool:
        w = max(boxes[i].x1 for i in c) - min(boxes[i].x0 for i in c)
        return len(c) <= 3 and w <= span_w * 0.30

    top: list[int] = []
    bottom: list[int] = []
    lo_i, hi_i = 0, len(comps)
    while lo_i < hi_i - 1 and is_small(comps[lo_i]):
        top.extend(comps[lo_i])
        lo_i += 1
    while hi_i > lo_i + 1 and is_small(comps[hi_i - 1]):
        bottom = comps[hi_i - 1] + bottom
        hi_i -= 1
    mid = [i for c in comps[lo_i:hi_i] for i in c]
    return _visual_sort(top, boxes), mid, _visual_sort(bottom, boxes)


def _xy_cut(indices: list[int], boxes: Sequence[Box], *, relaxed: bool = False) -> list[int]:
    if len(indices) <= 1:
        return list(indices)
    bs = [boxes[i] for i in indices]
    span_w = max(b.x1 for b in bs) - min(b.x0 for b in bs)
    divs = _column_dividers(bs, relaxed=relaxed)
    margin = max(10.0, min(20.0, span_w * 0.035))

    spanning = [
        i for i in indices if divs and _is_spanning(boxes[i], divs, margin, relaxed=relaxed)
    ]
    if spanning and divs:
        sp_sorted = sorted(spanning, key=lambda i: (boxes[i].y0, boxes[i].x0))
        seps: list[_Separator] = []
        for i in sp_sorted:
            b = boxes[i]
            if seps and b.y0 <= seps[-1].y1 + 3.0:
                last = seps[-1]
                seps[-1] = _Separator(last.y0, max(last.y1, b.y1), [*last.members, i])
            else:
                seps.append(_Separator(b.y0, b.y1, [i]))

        assigned: set[int] = set(spanning)
        narrow: list[int] = []
        for i in indices:
            if i in assigned:
                continue
            cy = (boxes[i].y0 + boxes[i].y1) / 2
            absorbed = False
            for sep in seps:
                if sep.y0 - 1.0 <= cy <= sep.y1 + 1.0:
                    sep.members.append(i)
                    assigned.add(i)
                    absorbed = True
                    break
            if not absorbed:
                narrow.append(i)

        mids = [(s.y0 + s.y1) / 2 for s in seps]
        bands: list[list[int]] = [[] for _ in range(len(seps) + 1)]
        for i in narrow:
            cy = (boxes[i].y0 + boxes[i].y1) / 2
            slot = sum(1 for m in mids if cy >= m)
            bands[slot].append(i)

        out: list[int] = []
        for s in range(len(seps)):
            out.extend(_xy_cut(bands[s], boxes, relaxed=relaxed))
            out.extend(_visual_sort(seps[s].members, boxes))
        out.extend(_xy_cut(bands[-1], boxes, relaxed=relaxed))
        return out

    if divs:
        top, mid, bottom = _peel_margin_labels(indices, boxes)
        groups: list[list[int]] = [[] for _ in range(len(divs) + 1)]
        for i in mid:
            cx = (boxes[i].x0 + boxes[i].x1) / 2
            slot = sum(1 for d in divs if cx >= d)
            groups[slot].append(i)
        out = list(top)
        for g in groups:
            if g:
                out.extend(_xy_cut(g, boxes, relaxed=relaxed))
        out.extend(bottom)
        return out

    return _visual_sort(indices, boxes)


def order_boxes(
    boxes: Sequence[Box],
    page_width: float | None = None,
    page_height: float | None = None,
    *,
    relaxed: bool = False,
) -> tuple[int, ...]:
    """按递归横纵切分（任意栏数）返回输入框的阅读顺序（原始下标元组）。"""
    if not boxes:
        return ()
    if len(boxes) == 1:
        return (0,)
    _ = (page_width, page_height)
    ordered = _xy_cut(list(range(len(boxes))), boxes, relaxed=relaxed)
    # 防御性去重并补齐，保证输出是 0..n-1 的一个排列。
    seen: set[int] = set()
    clean: list[int] = []
    for index in ordered:
        if index not in seen:
            seen.add(index)
            clean.append(index)
    for index in range(len(boxes)):
        if index not in seen:
            clean.append(index)
    return tuple(clean)


def max_columns_in_bands(boxes: Sequence[Box], *, relaxed: bool = False) -> int:
    """估算页面正文区域的最大栏数（供 `Page.columns` 元数据使用）。"""
    if len(boxes) < 6:
        return 1
    dividers = _column_dividers(list(boxes), relaxed=relaxed)
    return max(1, min(_MAX_COLUMNS, len(dividers) + 1))
