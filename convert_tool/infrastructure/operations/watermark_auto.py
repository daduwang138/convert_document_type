"""自动去除水印：不要求用户知道水印形态。

两条识别路径并行执行，命中哪条删哪条：
1. 图片型：尺寸远小于页面、且在多页重复出现的小图（扫描件 App 角标 / logo）
2. 文字型：跨页重复、且带水印特征（旋转 / 超大字号 / 满宽 / 浅灰色）的文本
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from pathlib import Path

from .image_watermark import detect_watermarks as detect_image_watermarks

# 文字水印通常覆盖大部分页面，取页数的 60% 作为默认阈值。
MIN_TEXT_PAGES_RATIO = 0.6
MAX_TEXT_LENGTH = 30
LARGE_FONT = 24.0
WIDE_TEXT_RATIO = 0.4
# 页脚/页眉带内的常规小字（页码、单位名）跨页重复属正常版式，排除。
EDGE_BAND = 0.92
EDGE_TOP_BAND = 0.06


def _is_light_color(color: int) -> bool:
    red, green, blue = (color >> 16) & 255, (color >> 8) & 255, color & 255
    return min(red, green, blue) > 150 and max(red, green, blue) - min(red, green, blue) < 40


def _is_watermark_like(span: dict, direction, page_width: float, page_height: float) -> bool:
    """单个文本片段是否具备水印外观特征。"""
    x0, y0, x1, y1 = span["bbox"]
    size = float(span.get("size", 0))
    in_edge_band = y0 > page_height * EDGE_BAND or y1 < page_height * EDGE_TOP_BAND
    if in_edge_band and size < LARGE_FONT:
        return False
    if abs(direction[0] - 1) > 0.01 or abs(direction[1]) > 0.01:
        return True
    if size >= LARGE_FONT:
        return True
    if page_width > 0 and (x1 - x0) / page_width >= WIDE_TEXT_RATIO:
        return True
    return _is_light_color(int(span.get("color", 0)))


def collect_text_candidates(
    document,
) -> dict[str, list[tuple[int, tuple[float, float, float, float]]]]:
    """按文本聚合其在各页的可疑出现位置（同页重复只记一次）。"""
    groups: dict[str, list[tuple[int, tuple[float, float, float, float]]]] = {}
    for page in document:
        page_width, page_height = page.rect.width, page.rect.height
        if page_width <= 0 or page_height <= 0:
            continue
        on_page: set[str] = set()
        for block in page.get_text("dict").get("blocks", []):
            for line in block.get("lines", []):
                direction = line.get("dir", (1, 0))
                for span in line.get("spans", []):
                    text = (span.get("text") or "").strip()
                    if not 2 <= len(text) <= MAX_TEXT_LENGTH or text in on_page:
                        continue
                    if not _is_watermark_like(span, direction, page_width, page_height):
                        continue
                    on_page.add(text)
                    groups.setdefault(text, []).append((page.number, tuple(span["bbox"])))
    return groups


def detect_text_watermarks(
    document, min_pages: int | None = None
) -> dict[int, list[tuple[float, float, float, float]]]:
    """返回 {页序号: [文本水印矩形]}。"""
    if document.page_count == 0:
        return {}
    threshold = min_pages or max(2, math.ceil(document.page_count * MIN_TEXT_PAGES_RATIO))
    hits: dict[int, list[tuple[float, float, float, float]]] = {}
    for items in collect_text_candidates(document).values():
        if len({page for page, _ in items}) < threshold:
            continue
        for page, bbox in items:
            hits.setdefault(page, []).append(bbox)
    return hits


def remove_auto_watermarks(
    sources: Sequence[Path],
    target: Path,
    min_pages: int | None = None,
    max_width_ratio: float = 0.35,
    max_height_ratio: float = 0.2,
) -> tuple[int, int]:
    """删除文字水印与图片水印，返回 (文字命中数, 图片命中数)。"""
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    pymupdf = load_pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        text_hits = detect_text_watermarks(document, min_pages)
        image_hits = detect_image_watermarks(
            document, min_pages or 2, max_width_ratio, max_height_ratio
        )
        if not text_hits and not image_hits:
            return (0, 0)
        for index in sorted(set(text_hits) | set(image_hits)):
            page = document[index]
            for bbox in text_hits.get(index, []):
                page.add_redact_annot(pymupdf.Rect(*bbox), fill=(1, 1, 1))
            if text_hits.get(index):
                page.apply_redactions()
            for bbox in image_hits.get(index, []):
                page.add_redact_annot(pymupdf.Rect(*bbox), fill=(1, 1, 1))
            if image_hits.get(index):
                page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_REMOVE)
        document.save(str(target), garbage=4, deflate=True)
        return (
            sum(len(item) for item in text_hits.values()),
            sum(len(item) for item in image_hits.values()),
        )
    finally:
        document.close()
