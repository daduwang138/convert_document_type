"""去除图片型水印（扫描件常见：App 角标、印章式 logo）。

与文字水印不同，这类水印是贴在页面上的小图片，无法用文本匹配删除。
判定依据：尺寸远小于页面 + 在多页重复出现在相近位置，符合"水印"特征而非正文插图。
"""

from __future__ import annotations

from dataclasses import dataclass

# 同一水印在不同页的位置会有像素级偏移，用归一化容差聚类而非固定网格。
_POSITION_TOLERANCE = 0.02
_SIZE_TOLERANCE = 0.05
# 单页扫描件水印常见形态：整页扫描图上叠一张稀疏透明（SMask）的小图（文字水印）。
# 透明蒙版覆盖率过低通常是整块透明空图，过高则更像印章/签名/彩色 logo，不做单页自动删除。
_MIN_OVERLAY_COVERAGE = 0.001
_MAX_OVERLAY_COVERAGE = 0.25
_BACKGROUND_MIN_AREA_RATIO = 0.5


@dataclass(frozen=True)
class ImageCandidate:
    page: int
    xref: int
    rect: tuple[float, float, float, float]
    center: tuple[float, float]
    width_ratio: float
    height_ratio: float
    transparent_overlay: bool = False


def _smask_coverage(document, smask: int, cache: dict[int, float]) -> float:
    """返回 SMask 中非透明像素占比；失败按 0 处理。"""
    if smask <= 0:
        return 0.0
    if smask in cache:
        return cache[smask]
    try:
        from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

        pixmap = load_pymupdf().Pixmap(document, smask)
        samples = pixmap.samples
        if not samples:
            coverage = 0.0
        else:
            coverage = sum(1 for value in samples if value > 16) / len(samples)
    except Exception:  # 蒙版解析失败按非透明处理，避免误删
        coverage = 0.0
    cache[smask] = coverage
    return coverage


def _overlay_color_is_neutral(
    document,
    xref: int,
    smask: int,
    cache: dict[tuple[int, int], bool],
) -> bool:
    """非透明像素是否接近中性灰/黑；彩色印章、logo 不按单页文字水印误删。"""
    key = (xref, smask)
    if key in cache:
        return cache[key]
    neutral = True
    try:
        from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

        pymupdf = load_pymupdf()
        color = pymupdf.Pixmap(document, xref)
        mask = pymupdf.Pixmap(document, smask)
        if color.n == 3 and color.width == mask.width and color.height == mask.height:
            samples = color.samples
            alpha = mask.samples
            covered = 0
            saturation_sum = 0
            for index in range(color.width * color.height):
                if alpha[index] <= 16:
                    continue
                base = index * 3
                red, green, blue = samples[base], samples[base + 1], samples[base + 2]
                saturation_sum += max(red, green, blue) - min(red, green, blue)
                covered += 1
            if covered and saturation_sum / covered > 60:
                neutral = False
    except Exception:
        neutral = True
    cache[key] = neutral
    return neutral


def collect_candidates(
    document,
    max_width_ratio: float = 0.35,
    max_height_ratio: float = 0.2,
) -> list[ImageCandidate]:
    """收集全文档中尺寸足够小的图片及其归一化位置。"""
    candidates: list[ImageCandidate] = []
    smask_cache: dict[int, float] = {}
    color_cache: dict[tuple[int, int], bool] = {}
    for page_index, page in enumerate(document):
        page_w, page_h = page.rect.width, page.rect.height
        if page_w <= 0 or page_h <= 0:
            continue
        entries: list[tuple[int, int, tuple[float, float, float, float]]] = []
        seen_xrefs: set[int] = set()
        for image in page.get_images(full=True):
            xref = image[0]
            # 1×1 占位图（部分工具删除图片后留下）不参与水印识别。
            if len(image) > 3 and image[2] <= 1 and image[3] <= 1:
                continue
            smask = int(image[1]) if len(image) > 1 else 0
            if xref in seen_xrefs:
                continue
            seen_xrefs.add(xref)
            for rect in page.get_image_rects(xref):
                if rect.is_empty or rect.is_infinite:
                    continue
                entries.append((xref, smask, (rect.x0, rect.y0, rect.x1, rect.y1)))
        if not entries:
            continue
        page_area = page_w * page_h
        has_background_image = any(
            (rect[2] - rect[0]) * (rect[3] - rect[1]) / page_area >= _BACKGROUND_MIN_AREA_RATIO
            for _xref, _smask, rect in entries
        )
        for xref, smask, rect in entries:
            width_ratio = (rect[2] - rect[0]) / page_w
            height_ratio = (rect[3] - rect[1]) / page_h
            if width_ratio > max_width_ratio or height_ratio > max_height_ratio:
                continue
            overlay = False
            if has_background_image and smask > 0:
                coverage = _smask_coverage(document, smask, smask_cache)
                overlay = (
                    _MIN_OVERLAY_COVERAGE <= coverage <= _MAX_OVERLAY_COVERAGE
                    and _overlay_color_is_neutral(document, xref, smask, color_cache)
                )
            candidates.append(
                ImageCandidate(
                    page=page_index,
                    xref=xref,
                    rect=rect,
                    center=((rect[0] + rect[2]) / 2 / page_w, (rect[1] + rect[3]) / 2 / page_h),
                    width_ratio=width_ratio,
                    height_ratio=height_ratio,
                    transparent_overlay=overlay,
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
    """返回 {页序号: [水印矩形]}：跨页重复的小图，或整页扫描图上的稀疏透明叠图。"""
    candidates = collect_candidates(document, max_width_ratio, max_height_ratio)
    clusters: list[list[ImageCandidate]] = []
    for candidate in candidates:
        for cluster in clusters:
            if _same_watermark(cluster[0], candidate):
                cluster.append(candidate)
                break
        else:
            clusters.append([candidate])

    hits: dict[int, list[tuple[float, float, float, float]]] = {}

    def _add(item: ImageCandidate) -> None:
        page_hits = hits.setdefault(item.page, [])
        if item.rect not in page_hits:
            page_hits.append(item.rect)

    for cluster in clusters:
        if len({item.page for item in cluster}) < min_pages:
            continue
        for item in cluster:
            _add(item)
    # 单页扫描件也可能带水印：整页底图上叠一张稀疏透明的小图，不要求跨页重复。
    for candidate in candidates:
        if candidate.transparent_overlay:
            _add(candidate)
    return hits
