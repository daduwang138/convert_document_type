"""去除图片型水印（扫描件常见：App 角标、印章式 logo）。

与文字水印不同，这类水印是贴在页面上的小图片，无法用文本匹配删除。
判定依据：尺寸远小于页面 + 在多页重复出现在相近位置，符合"水印"特征而非正文插图。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

# 同一水印在不同页的位置会有像素级偏移，用归一化容差聚类而非固定网格。
_POSITION_TOLERANCE = 0.02
_SIZE_TOLERANCE = 0.05


@dataclass(frozen=True)
class ImageCandidate:
    page: int
    rect: tuple[float, float, float, float]
    center: tuple[float, float]
    width_ratio: float
    height_ratio: float


def collect_candidates(
    document,
    max_width_ratio: float = 0.35,
    max_height_ratio: float = 0.2,
) -> list[ImageCandidate]:
    """收集全文档中尺寸足够小的图片及其归一化位置。"""
    candidates: list[ImageCandidate] = []
    for page_index, page in enumerate(document):
        page_w, page_h = page.rect.width, page.rect.height
        if page_w <= 0 or page_h <= 0:
            continue
        seen_xrefs: set[int] = set()
        for image in page.get_images(full=True):
            xref = image[0]
            if xref in seen_xrefs:
                continue
            seen_xrefs.add(xref)
            for rect in page.get_image_rects(xref):
                width_ratio = (rect.x1 - rect.x0) / page_w
                height_ratio = (rect.y1 - rect.y0) / page_h
                if width_ratio > max_width_ratio or height_ratio > max_height_ratio:
                    continue
                candidates.append(
                    ImageCandidate(
                        page=page_index,
                        rect=(rect.x0, rect.y0, rect.x1, rect.y1),
                        center=(
                            (rect.x0 + rect.x1) / 2 / page_w,
                            (rect.y0 + rect.y1) / 2 / page_h,
                        ),
                        width_ratio=width_ratio,
                        height_ratio=height_ratio,
                    )
                )
    return candidates


def _same_watermark(left: ImageCandidate, right: ImageCandidate) -> bool:
    dx = abs(left.center[0] - right.center[0])
    dy = abs(left.center[1] - right.center[1])
    if dx > _POSITION_TOLERANCE or dy > _POSITION_TOLERANCE:
        return False
    return (
        abs(left.width_ratio - right.width_ratio) <= _SIZE_TOLERANCE
        and abs(left.height_ratio - right.height_ratio) <= _SIZE_TOLERANCE
    )


def detect_watermarks(
    document,
    min_pages: int = 2,
    max_width_ratio: float = 0.35,
    max_height_ratio: float = 0.2,
) -> dict[int, list[tuple[float, float, float, float]]]:
    """返回 {页序号: [水印矩形]}；只保留跨页重复出现的小图位置。"""
    clusters: list[list[ImageCandidate]] = []
    for candidate in collect_candidates(document, max_width_ratio, max_height_ratio):
        for cluster in clusters:
            if _same_watermark(cluster[0], candidate):
                cluster.append(candidate)
                break
        else:
            clusters.append([candidate])

    hits: dict[int, list[tuple[float, float, float, float]]] = {}
    for cluster in clusters:
        if len({item.page for item in cluster}) < min_pages:
            continue
        for item in cluster:
            hits.setdefault(item.page, []).append(item.rect)
    return hits


def remove_image_watermarks(
    sources: Sequence[Path],
    target: Path,
    min_pages: int,
    max_width_ratio: float,
    max_height_ratio: float,
) -> int:
    """用白色色块覆盖水印区域并返回处理数量。"""
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    pymupdf = load_pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        hits = detect_watermarks(document, min_pages, max_width_ratio, max_height_ratio)
        if not hits:
            return 0
        removed = 0
        for page_index, rects in hits.items():
            page = document[page_index]
            for x0, y0, x1, y1 in rects:
                page.add_redact_annot(pymupdf.Rect(x0, y0, x1, y1), fill=(1, 1, 1))
                removed += 1
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_REMOVE)
        document.save(str(target), garbage=4, deflate=True)
        return removed
    finally:
        document.close()
