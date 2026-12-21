"""逐页画像：用版面几何判定页面类型，而不是整份文档关键词匹配。

评分证据（都可从 PDF 直接量出来）：
* 长横线 / 长竖线围出的表格区域占页面比例；
* 文本行落在该区域内的比例；
* 区域内文本左边缘的离散列数（票据明细表通常 ≥ 5 列）；
* 页面是否横向（票据多为横向小页）；
* 票据关键词只作为弱信号，不再是一票否决。

分数 ≥ 0.70 判表单型，≤ 0.35 判正文型，中间为混合型。
超过取样上限的长文档只取前若干页画像（标记 sampled），避免整本扫描式探测拖慢转换。
"""

from __future__ import annotations

from pathlib import Path

from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

from ..source_cache import SourceTextCache, active_cache_for
from .ir import DocumentIR, PageIR, PageKind

_SAMPLE_LIMIT = 12
_LONG_H_RATIO = 0.45
_LONG_V_RATIO = 0.20
_MIN_AREA_RATIO = 0.15
_FORM_THRESHOLD = 0.70
_BODY_THRESHOLD = 0.35
_COLUMN_BIN_PT = 8.0
_HINTS = ("发票", "票据", "增值税", "行程单", "火车票", "航空运输电子客票", "完税证明")


def _profile_page(page, index: int, *, cache: SourceTextCache | None = None) -> PageIR:
    width = float(page.rect.width)
    height = float(page.rect.height)
    blocks = (
        cache.page_dict(index)["blocks"] if cache is not None else page.get_text("dict")["blocks"]
    )
    text = cache.page_text(index) if cache is not None else page.get_text("text")
    # 复用几何模块的框线提取：它同时处理线段和矩形边，且合并共线碎片；
    # 自己只解析 'l' 会漏掉用矩形绘制的表格外框（发票 1 就是这种）。
    from ..form_layout_geometry import _collect_rules

    all_h, all_v = _collect_rules(page)
    horizontals = [
        (rule.pos, rule.start, rule.end) for rule in all_h if rule.length >= width * _LONG_H_RATIO
    ]
    verticals = [
        (rule.pos, rule.start, rule.end) for rule in all_v if rule.length >= height * _LONG_V_RATIO
    ]
    rules = len(horizontals) + len(verticals)
    lines: list[tuple[float, float, float]] = []
    for block in blocks:
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            spans = line.get("spans", [])
            if not spans or not "".join(span.get("text", "") for span in spans).strip():
                continue
            x0, y0, x1, y1 = line["bbox"]
            lines.append((x0, (y0 + y1) / 2, x1))
    images = sum(1 for block in blocks if block.get("type") == 1)

    area_ratio = 0.0
    inside_ratio = 0.0
    column_count = 0
    if len(horizontals) >= 3 and len(verticals) >= 2:
        x0 = min(item[0] for item in verticals)
        x1 = max(item[0] for item in verticals)
        y0 = min(item[0] for item in horizontals)
        y1 = max(item[0] for item in horizontals)
        area_ratio = max(0.0, (x1 - x0) * (y1 - y0)) / max(1.0, width * height)
        if area_ratio >= _MIN_AREA_RATIO:
            # line = (x0, y 中心, x1)；用 x 左边缘和 y 中心判断是否在表格区域内。
            inside = [
                line
                for line in lines
                if x0 - 1 <= line[0] <= x1 + 1 and y0 - 1 <= line[1] <= y1 + 1
            ]
            inside_ratio = len(inside) / max(1, len(lines))
            bins = {round(line[0] / _COLUMN_BIN_PT) for line in inside}
            column_count = len(bins)

    score = 0.0
    reasons: list[str] = []
    if area_ratio >= _MIN_AREA_RATIO:
        score += 0.45
        reasons.append(f"表格区域 {area_ratio:.0%}")
    if inside_ratio >= 0.6:
        score += 0.20
        reasons.append(f"区域内文字 {inside_ratio:.0%}")
    elif inside_ratio >= 0.35:
        score += 0.10
    if column_count >= 5:
        score += 0.20
        reasons.append(f"文本列 {column_count}")
    elif column_count >= 3:
        score += 0.10
    if width > height * 1.15:
        score += 0.10
        reasons.append("横向页面")
    if any(hint in text for hint in _HINTS):
        score += 0.15
        reasons.append("票据关键词")

    if score >= _FORM_THRESHOLD:
        kind = PageKind.FORM
    elif score <= _BODY_THRESHOLD:
        kind = PageKind.BODY
    else:
        kind = PageKind.MIXED
    return PageIR(
        index=index,
        width=width,
        height=height,
        kind=kind,
        form_score=round(score, 3),
        line_count=len(lines),
        rule_count=rules,
        image_count=images,
        table_area_ratio=round(area_ratio, 3),
        column_count=column_count,
        reasons=tuple(reasons),
    )


def profile_document(
    path: Path,
    *,
    sample_limit: int = _SAMPLE_LIMIT,
    cache: SourceTextCache | None = None,
) -> DocumentIR:
    """读取 PDF 并给出逐页画像；长文档只取前 `sample_limit` 页。

    传入 ``cache``，或当前线程已针对该路径启用缓存时，复用已打开的文档与已解析的
    页面文本，避免同一次转换里为画像再开一遍源 PDF。
    """
    cache = cache if cache is not None else active_cache_for(path)
    if cache is not None:
        total = cache.page_count
        count = min(total, sample_limit)
        document = cache.document
        pages = tuple(_profile_page(document[index], index, cache=cache) for index in range(count))
        return DocumentIR(source=Path(path), pages=pages, sampled=count < total)
    pymupdf = load_pymupdf()
    document = pymupdf.open(str(path))
    try:
        total = document.page_count
        count = min(total, sample_limit)
        pages = tuple(_profile_page(document[index], index) for index in range(count))
        return DocumentIR(source=Path(path), pages=pages, sampled=count < total)
    finally:
        document.close()
