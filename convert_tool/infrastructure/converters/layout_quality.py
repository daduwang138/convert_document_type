"""页数匹配后的流式版面质量评估。

页数一致是第一道门禁，但仅页数一致不足以证明流式稿可交付：密集中文专利可能
通过局部负缩进把内容压回相同页数，却出现段号错位、孤儿折行和横向漂移。
本模块用源 PDF 与 Word 回导 PDF 的行基线做轻量几何评分，供页数守护在最终
保真链后决定是否保守回退固定版式。

评分口径与 ``tools.eval_layout_iou`` 的行位置分保持同一思路；生产代码不能依赖
tools 目录，因此在这里保留一份最小实现。
"""

from __future__ import annotations

import logging
import tempfile
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

# 公开样本经页数守护后最低也在 0.91/0.81 附近；奖项专利“压回 16 页但错位”的
# 实验稿为 0.6488/0.2304。阈值取在两者之间，并要求两项同时偏低，避免误伤。
FALLBACK_LINE_POSITION = 0.80
FALLBACK_LINE_ALIGNED = 0.60
MIN_MATCHED_LINES = 100
MAX_EVAL_PAGES = 40
_SHORT_LINE_SLACK_PT = 1.5


@dataclass(frozen=True)
class LayoutQuality:
    """按匹配行数加权的行级版面分数。"""

    line_position: float
    line_aligned: float
    matched_lines: int
    evaluated_pages: int

    @property
    def low_quality(self) -> bool:
        return (
            self.matched_lines >= MIN_MATCHED_LINES
            and self.line_position < FALLBACK_LINE_POSITION
            and self.line_aligned < FALLBACK_LINE_ALIGNED
        )


def _informative(text: str) -> str:
    return "".join(char for char in text if not char.isspace())


def _page_lines(page) -> list[dict]:
    rows: list[dict] = []
    for block in page.get_text("dict").get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            text = "".join(str(span.get("text") or "") for span in line.get("spans", []))
            key = _informative(text)
            if not key:
                continue
            origin_span = next((span for span in line.get("spans", []) if span.get("origin")), None)
            if origin_span is None:
                continue
            x0, _y0, x1, _y1 = line.get("bbox", (0.0, 0.0, 0.0, 0.0))
            size = max(
                (float(span.get("size") or 0.0) for span in line.get("spans", [])),
                default=0.0,
            )
            rows.append(
                {
                    "key": key,
                    "bx": float(origin_span["origin"][0]),
                    "by": float(origin_span["origin"][1]),
                    "width": float(x1) - float(x0),
                    "size": size,
                }
            )
    rows.sort(key=lambda item: (item["by"], item["bx"]))
    return rows


def _line_deltas(source: dict, target: dict) -> tuple[float, float, float]:
    pitch = max(float(source.get("size") or 0.0) * 1.2, 2.0)
    dy = abs(float(target["by"]) - float(source["by"])) / pitch
    dx = abs(float(target["bx"]) - float(source["bx"]))
    dw = abs(float(target["width"]) - float(source["width"])) / max(float(source["width"]), 1.0)
    return dy, dx, dw


def _match_cost(source: dict, target: dict) -> float:
    dy, dx, dw = _line_deltas(source, target)
    return dy / 0.5 + dx / 8.0 + dw / 0.10


def _hungarian(cost: list[list[float]]) -> list[int]:
    """矩形最小权分配；同名行分组很小，使用 O(n^3) 势函数实现。"""
    m = len(cost)
    n = len(cost[0]) if m else 0
    if m == 0 or n == 0:
        return [-1] * m

    u = [0.0] * (m + 1)
    v = [0.0] * (n + 1)
    p = [0] * (n + 1)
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
                if used[j]:
                    continue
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
    for column in range(1, n + 1):
        if p[column] != 0:
            assignment[p[column] - 1] = column - 1
    return assignment


def _assign_pairs(cost: list[list[float]]) -> list[tuple[int, int]]:
    m = len(cost)
    if m == 0:
        return []
    n = len(cost[0])
    if n == 0:
        return []
    if m <= n:
        columns = _hungarian(cost)
        return [(i, j) for i, j in enumerate(columns) if j >= 0]

    transposed = [list(column) for column in zip(*cost, strict=True)]
    source_columns = _hungarian(transposed)
    return [
        (source_index, target_index)
        for target_index, source_index in enumerate(source_columns)
        if source_index >= 0
    ]


def _line_position(source_lines: list[dict], target_lines: list[dict]) -> tuple[float, float, int]:
    if not source_lines:
        return 0.0, 0.0, 0

    buckets: dict[str, list[tuple[int, dict]]] = {}
    prefixes: dict[str, list[tuple[int, dict]]] = {}
    for index, line in enumerate(target_lines):
        buckets.setdefault(line["key"], []).append((index, line))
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
            if len(key) >= 6:
                prefix_sources.extend(group)
            continue
        cost = [[_match_cost(source, target) for _index, target in candidates] for source in group]
        for source_index, target_index_in_group in _assign_pairs(cost):
            target_index, target = candidates[target_index_in_group]
            if target_index in used_targets:
                continue
            used_targets.add(target_index)
            pairs.append((group[source_index], target))

    for source in prefix_sources:
        candidates = prefixes.get(source["key"][:8])
        if candidates and len(candidates) == 1:
            target_index, target = candidates[0]
            if target_index not in used_targets:
                used_targets.add(target_index)
                pairs.append((source, target))

    if not pairs:
        return 0.0, 0.0, 0

    score_sum = 0.0
    aligned = 0
    for source, target in pairs:
        dy, dx, dw = _line_deltas(source, target)
        width = max(float(source["width"]), 1.0)
        dw_abs = abs(dw) * width
        dw_score_span = max(0.10 * width, 2 * _SHORT_LINE_SLACK_PT)
        score_sum += (
            0.5 * max(0.0, 1 - dy / 0.5)
            + 0.25 * max(0.0, 1 - dx / 8.0)
            + 0.25 * max(0.0, 1 - dw_abs / dw_score_span)
        )
        if dy <= 0.15 and dx <= 1.5 and (abs(dw) <= 0.05 or dw_abs <= _SHORT_LINE_SLACK_PT):
            aligned += 1

    count = len(pairs)
    return score_sum / count, aligned / count, count


def score_pdf_pair(
    source_pdf: Path,
    rendered_pdf: Path,
    *,
    max_pages: int = MAX_EVAL_PAGES,
) -> LayoutQuality | None:
    """对页数已一致的前 N 页做行级几何评分；无文本行时返回 None。"""
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    pymupdf = load_pymupdf()
    source_document = pymupdf.open(str(source_pdf))
    target_document = pymupdf.open(str(rendered_pdf))
    try:
        page_count = min(
            source_document.page_count,
            target_document.page_count,
            max_pages,
        )
        position_weighted = 0.0
        aligned_weighted = 0.0
        matched_total = 0
        evaluated_pages = 0
        for index in range(page_count):
            position, aligned, matched = _line_position(
                _page_lines(source_document[index]),
                _page_lines(target_document[index]),
            )
            if matched <= 0:
                continue
            position_weighted += position * matched
            aligned_weighted += aligned * matched
            matched_total += matched
            evaluated_pages += 1
        if matched_total < MIN_MATCHED_LINES:
            return None
        return LayoutQuality(
            line_position=round(position_weighted / matched_total, 4),
            line_aligned=round(aligned_weighted / matched_total, 4),
            matched_lines=matched_total,
            evaluated_pages=evaluated_pages,
        )
    finally:
        source_document.close()
        target_document.close()


def assess_docx_layout(
    source_pdf: Path, docx_path: Path, *, rendered_pdf: Path | None = None
) -> LayoutQuality | None:
    """用本机 Office/WPS 回导 DOCX 并评分；任何环境/渲染异常都不阻断主流程。

    `rendered_pdf` 为调用方已经渲染好的 DOCX 回导 PDF 时直接复用同一份产物，
    页数核验与版面评分共用一次 Office 渲染；未提供时才自行渲染。
    """
    try:
        if rendered_pdf is not None:
            return score_pdf_pair(source_pdf, rendered_pdf)
        from .page_guard import _render_docx_to_pdf

        with tempfile.TemporaryDirectory(prefix="docx-layout-quality-") as folder:
            rendered = _render_docx_to_pdf(docx_path, Path(folder))
            if rendered is None:
                return None
            return score_pdf_pair(source_pdf, rendered)
    except Exception as error:  # noqa: BLE001 - 质量门是保守增强，不能影响转换产物
        logger.info("流式版面质量评估跳过：%s", error)
        return None
