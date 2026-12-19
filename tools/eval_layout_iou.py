"""版面相似度评测：把「版面像不像」变成可复现的 0–1 数值。

口径（对标 Acrobat / ABBYY 的版面还原评测）：

1. **文本块 IoU**：源 PDF 与「DOCX 重新导出 PDF」同页的文本块，按 bbox 归一化坐标
   做一对一贪心匹配，取平均 IoU（越高越像原位）。
2. **块召回**：源页文本块里能与目标页匹配上的比例（版面结构是否被保留）。
3. **阅读顺序 Kendall τ**：匹配上的块在两侧按 (y, x) 排序，比较名次序列的一致性。
4. **页匹配率**：DOCX 会分页漂移（流式排版固有），按文本 3-gram Jaccard 给每张源页找
   最佳目标页，找不到即计为漂移页。

用法：

    py -3.12 -m tools.eval_layout_iou --only 公开- --max-pages 40 \
        --output docs/baselines/layout_iou.json --markdown docs/baselines/layout_iou.md

只评测有文本层的样本；扫描件没有 bbox 真值，不纳入。
"""

from __future__ import annotations

import argparse
import json
import tempfile
import time
from pathlib import Path

SAMPLE_DIR = Path("tests/测试文件")
# 版面相似度按页算，页数越多越慢；默认每份只取前 40 页，够反映版面质量。
DEFAULT_MAX_PAGES = 40
# 文本块过滤：太小的块（页码、眉标碎片）会让 IoU 统计失真。
MIN_BLOCK_CHARS = 4
MIN_BLOCK_AREA_RATIO = 0.0005
# 页匹配与块匹配的下限。
MIN_PAGE_SIMILARITY = 0.30
MIN_BLOCK_IOU = 0.20


def _pymupdf():
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    return load_pymupdf()


def informative(text: str) -> str:
    return "".join(char for char in text if not char.isspace())


def page_blocks(page) -> list[tuple[float, float, float, float, str]]:
    """页面文本块：返回归一化 bbox（0–1）+ 文本。"""
    rect = page.rect
    width = rect.width or 1.0
    height = rect.height or 1.0
    blocks = []
    for block in page.get_text("blocks"):
        x0, y0, x1, y1, text = block[0], block[1], block[2], block[3], block[4]
        if len(informative(text)) < MIN_BLOCK_CHARS:
            continue
        if ((x1 - x0) * (y1 - y0)) / (width * height) < MIN_BLOCK_AREA_RATIO:
            continue
        blocks.append((x0 / width, y0 / height, x1 / width, y1 / height, text))
    blocks.sort(key=lambda item: (item[1], item[0]))
    return blocks


def extract(path: Path, max_pages: int | None = None):
    """PDF → (每页文本, 每页块列表, 每页行锚点)。"""
    pymupdf = _pymupdf()
    document = pymupdf.open(str(path))
    try:
        pages = []
        for index, page in enumerate(document):
            if max_pages is not None and index >= max_pages:
                break
            pages.append((page.get_text("text"), page_blocks(page), page_lines(page)))
        return pages
    finally:
        document.close()


def iou(first, second) -> float:
    x0 = max(first[0], second[0])
    y0 = max(first[1], second[1])
    x1 = min(first[2], second[2])
    y1 = min(first[3], second[3])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    inter = (x1 - x0) * (y1 - y0)
    union = (
        (first[2] - first[0]) * (first[3] - first[1])
        + (second[2] - second[0]) * (second[3] - second[1])
        - inter
    )
    return inter / union if union > 0 else 0.0


def kendall_tau(first_order: list[int], second_order: list[int]) -> float:
    """两个名次序列的 Kendall τ；样本不足 2 对时返回 1.0。"""
    count = len(first_order)
    if count < 2:
        return 1.0
    concordant = 0
    discordant = 0
    for i in range(count):
        for j in range(i + 1, count):
            sign_first = first_order[i] - first_order[j]
            sign_second = second_order[i] - second_order[j]
            product = sign_first * sign_second
            if product > 0:
                concordant += 1
            elif product < 0:
                discordant += 1
    total = count * (count - 1) / 2
    return (concordant - discordant) / total


def page_spans(pages) -> list[tuple[int, int]]:
    """按实义字符累计，给每页算全文偏移区间。只取每页第一项（正文），容忍 2/3 元组。"""
    spans = []
    cursor = 0
    for page in pages:
        text = page[0]
        length = len(informative(text))
        spans.append((cursor, cursor + length))
        cursor += length
    return spans


def match_pages(source_pages, target_pages) -> list[tuple[int, int, float]]:
    """源页 → 目标页对齐：按「实义字符在全文中的位置」求交集。

    流式排版会重新分页（源 21 页可能变 23 页），按页号或 3-gram 相似度对齐都会
    大面积对不上；改用字符偏移区间归一化后，一页被拆到两页、两页并成一页都能对上。
    """
    source_spans = page_spans(source_pages)
    target_spans = page_spans(target_pages)
    used: set[int] = set()
    matches = []
    for source_index, (start, end) in enumerate(source_spans):
        if end <= start:
            continue
        best_index = -1
        best_score = 0.0
        for target_index, (target_start, target_end) in enumerate(target_spans):
            if target_index in used or target_end <= target_start:
                continue
            overlap = min(end, target_end) - max(start, target_start)
            if overlap <= 0:
                continue
            score = overlap / (end - start)
            if score > best_score:
                best_score = score
                best_index = target_index
        if best_index >= 0 and best_score >= MIN_PAGE_SIMILARITY:
            used.add(best_index)
            matches.append((source_index, best_index, min(best_score, 1.0)))
    return matches


def match_blocks(source_blocks, target_blocks):
    """块级贪心匹配：返回 [(源序号, 目标序号, IoU)]。"""
    candidates = []
    for source_index, source in enumerate(source_blocks):
        for target_index, target in enumerate(target_blocks):
            score = iou(source, target)
            if score >= MIN_BLOCK_IOU:
                candidates.append((score, source_index, target_index))
    candidates.sort(reverse=True)
    used_source: set[int] = set()
    used_target: set[int] = set()
    pairs = []
    for score, source_index, target_index in candidates:
        if source_index in used_source or target_index in used_target:
            continue
        used_source.add(source_index)
        used_target.add(target_index)
        pairs.append((source_index, target_index, score))
    pairs.sort(key=lambda item: item[0])
    return pairs


def page_lines(page) -> list[dict]:
    """行级锚点：基线原点（``span.origin``）+ 行宽 + 字号。

    不用 bbox 中心：bbox 高度会被源 PDF 的字体描述符撑大（同一行源 28.6 pt、
    Word 导回 9.9 pt，而两侧行距都是 18.0 pt），拿它算 IoU 上限只有 0.35，
    测出来的是字体元数据差异，不是版面差异。基线原点不受描述符影响。

    行首/行尾空白不算「字画在哪里」：源 PDF 常把表单缩进空格写成独立 span，
    LibreOffice 导出 PDF 时只保留视觉缩进、不再把空白字符写进文本层（例如
    病历表单源行 ``'        食物或药物过敏史：        '`` 的可见文字实际在
    x=115.6，目标也在 x=115.8）。若拿含空白的 line bbox 比较，会把完全对齐的
    可见文字误判成 dx≈44pt、dw≈47%。这里按 rawdict 字符坐标只取非空白字形
    的 origin 与左右边界，度量两侧可见墨迹的位置和宽度。
    """
    rows = []
    for block in page.get_text("rawdict")["blocks"]:
        if block.get("type") != 0:
            continue
        for line in block["lines"]:
            spans = line.get("spans") or []
            chars = [char for span in spans for char in span.get("chars") or []]
            text = "".join(str(char.get("c") or "") for char in chars)
            key = informative(text)
            if not key:
                continue
            # 逐字符记录：(origin_x, origin_y, bbox_x0, bbox_x1, span_size, bbox_height)。
            # LibreOffice 回导 PDF 时，Cambria Math 的个别符号（``⟨``/``⟩``/``∥``/``↦``）
            # 字形 bbox 会被撑到整个行框大小（11pt 符号宽 24.8pt、高 61.6pt），直接拿
            # bbox 算行宽会把起点/终点都对上的公式短行误判成宽 +70%。正常数学斜体字符
            # 也有同样偏高的 bbox，但宽度只有 0.5em；因此只在 bbox 宽 >1.5em 且高 >4em
            # 或宽 >4em 时判为异常，用 origin 与相邻字形起点估算可见范围。
            records: list[tuple[float, float, float, float, float, float]] = []
            for span in spans:
                span_size = max(float(span.get("size") or 0.0), 1.0)
                for char in span.get("chars") or []:
                    if not str(char.get("c") or "").strip() or not char.get("origin"):
                        continue
                    box = char.get("bbox") or (0.0, 0.0, 0.0, 0.0)
                    if float(box[2]) <= float(box[0]):
                        continue
                    records.append(
                        (
                            float(char["origin"][0]),
                            float(char["origin"][1]),
                            float(box[0]),
                            float(box[2]),
                            span_size,
                            float(box[3]) - float(box[1]),
                        )
                    )
            if not records:
                continue
            first_origin_x, first_origin_y = records[0][0], records[0][1]
            extents: list[tuple[float, float]] = []
            for index, record in enumerate(records):
                origin_x, _origin_y, box_x0, box_x1, span_size, box_height = record
                width = box_x1 - box_x0
                anomalous = width > 4.0 * span_size or (
                    box_height > 4.0 * span_size and width > 1.5 * span_size
                )
                if not anomalous:
                    extents.append((box_x0, box_x1))
                    continue
                next_origin = records[index + 1][0] if index + 1 < len(records) else None
                if next_origin is not None and next_origin > origin_x + 0.1:
                    right = next_origin
                else:
                    right = origin_x + 0.4 * span_size
                extents.append((origin_x, max(origin_x, right)))
            left = min(extent[0] for extent in extents)
            right = max(extent[1] for extent in extents)
            # 行字号取**最大** span：公式行开头常是 5–7 pt 的上下标，取首 span 会把整行
            # 的主字号（10 pt）算成 5 pt，pitch 跟着缩水，dy 一归一化就爆。
            size = max((float(item.get("size") or 0.0) for item in spans), default=0.0)
            rows.append(
                {
                    "key": key,
                    "bx": first_origin_x,
                    "by": first_origin_y,
                    "width": max(right - left, 0.0),
                    "size": size,
                }
            )
    rows.sort(key=lambda item: (item["by"], item["bx"]))
    return rows


def _line_deltas(line: dict, target: dict) -> tuple[float, float, float]:
    """两行的归一化纵向偏差、横向偏差（pt）、行宽相对误差。"""
    # dy 按**该行自己的字号 × 1.2** 归一，不用页级 pitch：公式页里成片的 5–8 pt
    # 上下标会把页级中位字号压到 4–5 pt，pitch 缩水后 10 pt 正文行错 1 pt 就被
    # 放大成半行，测出来的是「这一页小字多」，不是「这行排错了」。
    line_pitch = max(float(line.get("size") or 0.0) * 1.2, 2.0)
    dy = abs(target["by"] - line["by"]) / line_pitch
    dx = abs(target["bx"] - line["bx"])
    dw = abs(target["width"] - line["width"]) / max(line["width"], 1.0)
    return dy, dx, dw


def _match_cost(line: dict, target: dict) -> float:
    """同名行候选的分配代价：三项失分比例之和，越小越该配成一对。"""
    dy, dx, dw = _line_deltas(line, target)
    return dy / 0.5 + dx / 8.0 + dw / 0.10


def _hungarian(cost: list[list[float]]) -> list[int]:
    """矩形最小权分配（行数 ≤ 列数），返回每一行匹配到的列，未匹配为 -1。

    评测器是离线开发工具，不为此引入 scipy；同名行分组通常只有几行到几十行，
    O(n^3) 的经典势函数实现足够。
    """
    m = len(cost)
    n = len(cost[0]) if m else 0
    if m == 0 or n == 0:
        return [-1] * m
    u = [0.0] * (m + 1)
    v = [0.0] * (n + 1)
    p = [0] * (n + 1)  # p[j] = 与第 j 列匹配的行（1-based），0 表示空列
    way = [0] * (n + 1)
    for i in range(1, m + 1):
        p[0] = i
        j0 = 0
        minv = [float("inf")] * (n + 1)
        used = [False] * (n + 1)
        while True:
            used[j0] = True
            i0 = p[j0]
            delta = float("inf")
            j1 = 0
            for j in range(1, n + 1):
                if not used[j]:
                    cur = cost[i0 - 1][j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j] = cur
                        way[j] = j0
                    if minv[j] < delta:
                        delta = minv[j]
                        j1 = j
            for j in range(n + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while True:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
            if j0 == 0:
                break
    assignment = [-1] * m
    for j in range(1, n + 1):
        if p[j] != 0:
            assignment[p[j] - 1] = j - 1
    return assignment


def _assign_pairs(cost: list[list[float]]) -> list[tuple[int, int]]:
    """任意 m×n 代价矩阵的最优一一配对，返回 (行索引, 列索引)；多出来的一侧不配。"""
    m = len(cost)
    if m == 0:
        return []
    n = len(cost[0])
    if n == 0:
        return []
    if m <= n:
        columns = _hungarian(cost)
        return [(i, j) for i, j in enumerate(columns) if j >= 0]
    # 源多于目标：转置后按「目标→源」分配，再把坐标换回 (源, 目标)。
    transposed = [list(column) for column in zip(*cost, strict=True)]
    source_columns = _hungarian(transposed)
    return [
        (src_index, tgt_index)
        for tgt_index, src_index in enumerate(source_columns)
        if src_index >= 0
    ]


_SHORT_LINE_SLACK_PT = 1.5


def line_position(source_lines: list[dict], target_lines: list[dict]) -> tuple[float, float, int]:
    """按行比较「字画在哪里」：返回（位置分, 严格对齐率, 匹配行数）。

    分三项加权，全部与字体描述符无关：
    - 纵向 `dy`（按该行字号×1.2 归一）：半行以内线性给分，超出记 0；
    - 横向 `dx`（磅）：8 pt 以内线性给分；
    - 行宽相对误差 `dw`：10% 以内线性给分。

    同名行（公式里反复出现的 `t`/`0`/积分变量、表格里的数字）不能按出现顺序
    硬配：中间一行缺失或上下标改变提取顺序后，后续会整体错位，产生 dy 几十行高
    的假误差。这里在每个同名 key 组内按几何代价做全局最优一一分配；目标行不重复
    使用，目标不足时多出的源行不匹配（旧实现会让多个源行重复配到同一目标）。
    """
    if not source_lines:
        return 0.0, 0.0, 0

    buckets: dict[str, list[tuple[int, dict]]] = {}
    prefixes: dict[str, list[tuple[int, dict]]] = {}
    for index, line in enumerate(target_lines):
        buckets.setdefault(line["key"], []).append((index, line))
        # 整行对不上时退回「行首 8 个字」：目标页里相邻几行常被合成一行
        # （公共云 p1/p2 整页 0 匹配，但页相似度 1.00），文字明明在，只是被并了。
        if len(line["key"]) >= 6:
            prefixes.setdefault(line["key"][:8], []).append((index, line))

    source_groups: dict[str, list[dict]] = {}
    for line in source_lines:
        source_groups.setdefault(line["key"], []).append(line)

    used_targets: set[int] = set()
    pairs: list[tuple[dict, dict]] = []
    prefix_sources: list[dict] = []

    for key, group in source_groups.items():
        candidates = buckets.get(key)
        if not candidates:
            # 精确 key 整组缺失时，才允许走行首前缀兜底（与旧实现触发条件一致）。
            if len(key) >= 6:
                prefix_sources.extend(group)
            continue
        cost = [[_match_cost(src, target) for _index, target in candidates] for src in group]
        for src_index, target_index_in_group in _assign_pairs(cost):
            target_index, target = candidates[target_index_in_group]
            if target_index in used_targets:  # 理论上分配已去重，防御性判断
                continue
            used_targets.add(target_index)
            pairs.append((group[src_index], target))

    # 前缀兜底：目标侧前 8 字必须唯一，且该目标未被精确匹配占用。
    for line in prefix_sources:
        candidates = prefixes.get(line["key"][:8])
        if candidates and len(candidates) == 1:
            target_index, target = candidates[0]
            if target_index not in used_targets:
                used_targets.add(target_index)
                pairs.append((line, target))

    if not pairs:
        return 0.0, 0.0, 0

    scores = []
    aligned = 0
    for line, target in pairs:
        dy, dx, dw = _line_deltas(line, target)
        # 短行必须按**绝对宽度**判：5% 相对阈值在 10 pt 宽的行上只有 0.5 pt，
        # 低于 PDF 文本提取的 bearing 噪声（2 字公式碎片 `∥2` 量出 9.7 pt，
        # 同字号同字形的另一端可能量成 10.4 pt）。短行放宽到 1.5 pt 绝对容差。
        width = max(float(line["width"]), 1.0)
        dw_abs = abs(dw) * width
        dw_score_span = max(0.10 * width, 2 * _SHORT_LINE_SLACK_PT)
        scores.append(
            0.5 * max(0.0, 1 - dy / 0.5)
            + 0.25 * max(0.0, 1 - dx / 8.0)
            + 0.25 * max(0.0, 1 - dw_abs / dw_score_span)
        )
        if dy <= 0.15 and dx <= 1.5 and (abs(dw) <= 0.05 or dw_abs <= _SHORT_LINE_SLACK_PT):
            aligned += 1
    return sum(scores) / len(scores), aligned / len(scores), len(pairs)


def align_pages(source_pages, target_pages) -> list[tuple[int, int, float]]:
    """先把页配对。

    页数相同就**按页号直接配**：保留原版式模式的承诺就是页数严格 1:1，
    这时再按文本区间模糊匹配反而会配错——arXiv 第 19 页起整体偏移一页
    （`src19→tgt20`），把本来对齐的页算成错位。页数不同才退回文本匹配。
    """
    if len(source_pages) == len(target_pages):
        return [(index, index, 1.0) for index in range(len(source_pages))]
    return match_pages(source_pages, target_pages)


def evaluate(source: Path, output_pdf: Path, max_pages: int) -> dict:
    source_pages = extract(source, max_pages)
    target_pages = extract(output_pdf)
    if not source_pages:
        return {"status": "skipped", "reason": "源 PDF 无文本层或无可评页"}

    aligned_by_page = len(source_pages) == len(target_pages)
    matches = align_pages(source_pages, target_pages)
    if not matches:
        return {
            "status": "skipped",
            "reason": "DOCX 导回 PDF 后文本对不上（导出失败或版面被冲散）",
            "source_pages": len(source_pages),
            "target_pages": len(target_pages),
        }

    iou_sum = 0.0
    pair_count = 0
    source_blocks_total = 0
    matched_blocks_total = 0
    taus = []
    per_page = []
    position_sum = 0.0
    position_pages = 0
    aligned_sum = 0.0
    line_matches = 0
    source_lines_cache = {index: item[2] for index, item in enumerate(source_pages)}
    target_lines_cache = {index: item[2] for index, item in enumerate(target_pages)}
    for source_index, target_index, page_score in matches:
        source_blocks = source_pages[source_index][1]
        target_blocks = target_pages[target_index][1]
        pairs = match_blocks(source_blocks, target_blocks)
        pair_count += len(pairs)
        source_blocks_total += len(source_blocks)
        matched_blocks_total += len(pairs)
        if pairs:
            iou_sum += sum(score for _, _, score in pairs)
        source_order = [source_index_in_page for source_index_in_page, _, _ in pairs]
        target_order = [target_index_in_page for _, target_index_in_page, _ in pairs]
        taus.append(kendall_tau(source_order, target_order))
        position, aligned, lines_matched = line_position(
            source_lines_cache[source_index], target_lines_cache[target_index]
        )
        if lines_matched:
            position_sum += position
            aligned_sum += aligned
            line_matches += lines_matched
            position_pages += 1
        per_page.append(
            {
                "source_page": source_index + 1,
                "target_page": target_index + 1,
                "page_similarity": round(page_score, 4),
                "blocks": len(source_blocks),
                "matched": len(pairs),
                "mean_iou": round(
                    sum(score for _, _, score in pairs) / len(pairs) if pairs else 0.0, 4
                ),
                "line_position": round(position, 4),
                "line_aligned": round(aligned, 4),
                "lines": lines_matched,
            }
        )

    return {
        "status": "ok",
        "source_pages": len(source_pages),
        "target_pages": len(target_pages),
        "matched_pages": len(matches),
        "page_match_rate": round(len(matches) / len(source_pages), 4),
        "block_iou": round(iou_sum / pair_count, 4) if pair_count else 0.0,
        "block_recall": round(matched_blocks_total / source_blocks_total, 4)
        if source_blocks_total
        else 0.0,
        "reading_order_tau": round(sum(taus) / len(taus), 4) if taus else 0.0,
        "line_position": round(position_sum / position_pages, 4) if position_pages else 0.0,
        "line_aligned": round(aligned_sum / position_pages, 4) if position_pages else 0.0,
        "lines_matched": line_matches,
        "align": "page" if aligned_by_page else "text",
        "pages": per_page,
    }


def clip_pdf_pages(source: Path, workdir: Path, max_pages: int | None) -> tuple[Path, int]:
    """把评测输入截断为前 N 页，返回（实际评测 PDF, 原始页数）。

    ``--max-pages`` 旧实现只截断评分侧，转换器仍处理全文，导致 3 页评分对应几十页
    DOCX/回导 PDF，既慢又让页数守恒指标失真。评测前统一物理截断，保证转换、Office
    回导和评分都在同一页范围内。
    """
    pymupdf = _pymupdf()
    original = pymupdf.open(str(source))
    try:
        original_pages = original.page_count
        if max_pages is None or max_pages <= 0 or original_pages <= max_pages:
            return source, original_pages
        clipped_path = workdir / f"{source.stem}.first{max_pages}.pdf"
        clipped = pymupdf.open()
        try:
            clipped.insert_pdf(original, from_page=0, to_page=max_pages - 1)
            clipped.save(str(clipped_path))
        finally:
            clipped.close()
        return clipped_path, original_pages
    finally:
        original.close()


def convert_round_trip(
    source: Path, workdir: Path, layout: str = "flow"
) -> tuple[Path, float, str]:
    import os

    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.factory import build_converter_registry
    from convert_tool.infrastructure.external.libreoffice import LibreOfficeRunner
    from convert_tool.infrastructure.external.office_engine import OfficeEngine

    # 引擎优先级：任务级模式 > CONVERT_PDF_FIXED_LAYOUT；这里用环境变量切换。
    if layout == "fixed":
        os.environ["CONVERT_PDF_FIXED_LAYOUT"] = "1"
    else:
        os.environ.pop("CONVERT_PDF_FIXED_LAYOUT", None)
    registry = build_converter_registry()
    docx_path = workdir / (source.stem + ".docx")
    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    registry.resolve(key).convert(ConversionContext(key, source, docx_path))
    pdf_path = workdir / (source.stem + "-back.pdf")
    # 导回 PDF 必须走本机 Office/WPS：内置排版器会把表格文档抻成好几十页，
    # 拿它算版面 IoU 测的是我们的兜底渲染器，不是用户看到的 Word。
    office = OfficeEngine(LibreOfficeRunner())
    if office.supports(FileFormat("docx")):
        office.convert_to(docx_path, pdf_path, FileFormat("pdf"))
        renderer = office.describe()
    else:
        back_key = ConversionKey(FileFormat("docx"), FileFormat("pdf"))
        registry.resolve(back_key).convert(ConversionContext(back_key, docx_path, pdf_path))
        renderer = "内置排版（无 Office/LibreOffice）"
    return pdf_path, docx_path.stat().st_size / 1048576, renderer


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=SAMPLE_DIR)
    parser.add_argument("--only", default=None, help="只跑文件名包含该子串的样本")
    parser.add_argument("--exclude", default=None, help="跳过文件名包含该子串的样本")
    parser.add_argument("--max-pages", type=int, default=DEFAULT_MAX_PAGES)
    parser.add_argument("--limit", type=int, default=None, help="最多评测几份（按文件名排序）")
    parser.add_argument(
        "--layout",
        choices=("flow", "fixed"),
        default="flow",
        help="flow=可编辑（默认）· fixed=保留原版式",
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument("--markdown", type=Path)
    args = parser.parse_args()

    from convert_tool.infrastructure.converters.text_layer import has_usable_text_layer

    sources = sorted(args.dir.glob("*.pdf"))
    if args.only:
        sources = [path for path in sources if args.only in path.name]
    if args.exclude:
        sources = [path for path in sources if args.exclude not in path.name]
    if args.limit:
        sources = sources[: args.limit]

    rows = []
    with tempfile.TemporaryDirectory(prefix="layout-iou-") as temp:
        workdir = Path(temp)
        for source in sources:
            if not has_usable_text_layer(source):
                rows.append({"sample": source.name, "status": "skipped", "reason": "扫描件"})
                continue
            started = time.perf_counter()
            renderer = ""
            original_pages = None
            try:
                eval_source, original_pages = clip_pdf_pages(source, workdir, args.max_pages)
                back_pdf, docx_mb, renderer = convert_round_trip(eval_source, workdir, args.layout)
                row = evaluate(eval_source, back_pdf, args.max_pages)
            except Exception as error:  # noqa: BLE001 - 评测工具要能跑完整批
                row = {"status": "error", "reason": f"{type(error).__name__}: {error}"}
                docx_mb = 0.0
            row["sample"] = source.name
            if original_pages is not None:
                row["original_pages"] = original_pages
            row["renderer"] = renderer
            row["seconds"] = round(time.perf_counter() - started, 1)
            row["docx_mb"] = round(docx_mb, 2)
            rows.append(row)
            line = f"{source.name[:38]:40s} {row['status']:8s}"
            if row["status"] == "ok":
                line += (
                    f" 块IoU {row['block_iou']:.3f} 块召回 {row['block_recall']:.3f}"
                    f" 位置分 {row['line_position']:.3f} 对齐 {row['line_aligned']:.2f}"
                    f" 顺序τ {row['reading_order_tau']:.3f} 页匹配 {row['page_match_rate']:.2f}"
                    f" {row['seconds']}s"
                )
            else:
                line += f" {row.get('reason', '')[:50]}"
            print(line, flush=True)

    ok = [row for row in rows if row["status"] == "ok"]
    summary = {
        "samples": len(rows),
        "evaluated": len(ok),
        "mean_block_iou": round(sum(row["block_iou"] for row in ok) / len(ok), 4) if ok else 0.0,
        "mean_block_recall": round(sum(row["block_recall"] for row in ok) / len(ok), 4)
        if ok
        else 0.0,
        "mean_reading_order_tau": round(sum(row["reading_order_tau"] for row in ok) / len(ok), 4)
        if ok
        else 0.0,
        "mean_page_match_rate": round(sum(row["page_match_rate"] for row in ok) / len(ok), 4)
        if ok
        else 0.0,
        "mean_line_position": round(sum(row["line_position"] for row in ok) / len(ok), 4)
        if ok
        else 0.0,
        "mean_line_aligned": round(sum(row["line_aligned"] for row in ok) / len(ok), 4)
        if ok
        else 0.0,
    }
    payload = {
        "tool": "eval_layout_iou",
        "page_scope": f"转换前截断为前 {args.max_pages} 页",
        "standard": (
            "行位置分（基线锚）≥0.90 · 阅读顺序 τ ≥0.95 视为达标；"
            "块 IoU 受源 PDF 字体描述符影响，只作历史对照；页匹配率反映流式分页漂移"
        ),
        "summary": summary,
        "samples": rows,
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    if args.markdown:
        lines = [
            "# 版面相似度基线（块 IoU / 行位置分 / 阅读顺序 τ）",
            "",
            f"- 评测样本：{summary['samples']} 份（成功 {summary['evaluated']} 份）",
            f"- 平均行位置分：**{summary['mean_line_position']}**（基线锚，抗字体描述符干扰，目标 ≥0.90）",
            f"- 平均严格对齐率：**{summary['mean_line_aligned']}**（dy≤0.15 行距、dx≤1.5 pt、行宽误差≤5%）",
            f"- 平均文本块 IoU：{summary['mean_block_iou']}（受 bbox 高度污染，只作历史对照）",
            f"- 平均块召回：**{summary['mean_block_recall']}**",
            f"- 平均阅读顺序 Kendall τ：**{summary['mean_reading_order_tau']}**（目标 ≥0.95）",
            f"- 平均页匹配率：{summary['mean_page_match_rate']}（流式排版会分页漂移）",
            f"- 评分范围：转换前物理截断为前 {args.max_pages} 页；JSON 的 `original_pages` 记录原文档总页数",
            "",
            "| 样本 | 状态 | 行位置分 | 严格对齐 | 块 IoU | 块召回 | 顺序 τ | 页匹配 | 源页/目标页 | 耗时 |",
            "|---|---|---|---|---|---|---|---|---|---|",
        ]
        for row in rows:
            if row["status"] == "ok":
                lines.append(
                    f"| {row['sample']} | ok | {row['line_position']:.3f} "
                    f"| {row['line_aligned']:.2f} | {row['block_iou']:.3f} "
                    f"| {row['block_recall']:.3f} "
                    f"| {row['reading_order_tau']:.3f} | {row['page_match_rate']:.2f} "
                    f"| {row['source_pages']}/{row['target_pages']} | {row['seconds']}s |"
                )
            else:
                lines.append(
                    f"| {row['sample']} | {row['status']} | — | — | — | — | — | — | — | "
                    f"{row.get('reason', '')[:40]} |"
                )
        args.markdown.write_text("\n".join(lines) + "\n", encoding="utf-8")
    if not args.output:
        print(text[-1200:])
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
