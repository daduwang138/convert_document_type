"""自动去除水印：不要求用户知道水印形态。

两条识别路径并行执行，命中哪条删哪条：
1. 图片型：尺寸远小于页面、且在多页重复出现的小图（扫描件 App 角标 / logo）
2. 文字型：跨页重复、且带水印特征（旋转 / 超大字号 / 满宽 / 浅灰色）的文本
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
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


@dataclass
class _XObjectSlot:
    owner_xref: int
    key: str
    entries: dict[str, int]


def _parse_xobject_dict(value: str) -> dict[str, int]:
    entries: dict[str, int] = {}
    for match in re.finditer(r"/([^\s/<>\[\]()]+)\s+(\d+)\s+\d+\s+R", value):
        entries[match.group(1)] = int(match.group(2))
    return entries


def _read_xobject_slot(document, container_xref: int) -> _XObjectSlot | None:
    kind, value = document.xref_get_key(container_xref, "Resources")
    if kind == "xref":
        resource_xref = int(value.split()[0])
        xkind, xvalue = document.xref_get_key(resource_xref, "XObject")
        if xkind == "dict":
            return _XObjectSlot(resource_xref, "XObject", _parse_xobject_dict(xvalue))
        if xkind == "xref":
            xobject_xref = int(xvalue.split()[0])
            obj = document.xref_object(xobject_xref, compressed=True)
            return _XObjectSlot(xobject_xref, "", _parse_xobject_dict(obj))
        return None
    if kind != "dict":
        return None
    xkind, xvalue = document.xref_get_key(container_xref, "Resources/XObject")
    if xkind == "dict":
        return _XObjectSlot(container_xref, "Resources/XObject", _parse_xobject_dict(xvalue))
    if xkind == "xref":
        xobject_xref = int(xvalue.split()[0])
        obj = document.xref_object(xobject_xref, compressed=True)
        return _XObjectSlot(xobject_xref, "", _parse_xobject_dict(obj))
    return None


def _write_xobject_slot(document, slot: _XObjectSlot, entries: dict[str, int]) -> None:
    body = "".join(f"/{name} {xref} 0 R" for name, xref in entries.items())
    text = f"<<{body}>>"
    if slot.key:
        document.xref_set_key(slot.owner_xref, slot.key, text)
    elif hasattr(document, "update_object"):
        document.update_object(slot.owner_xref, text)


def _container_stream_xrefs(document, page, container_xref: int) -> list[int]:
    if container_xref == page.xref:
        return list(page.get_contents())
    if document.xref_is_stream(container_xref):
        return [container_xref]
    return []


def _strip_target_images(
    document,
    page,
    container_xref: int,
    target_xrefs: set[int],
    visited: set[int],
) -> bool:
    """从页面/Form XObject 的内容流与资源表中彻底移除目标图片引用。"""
    slot = _read_xobject_slot(document, container_xref)
    if slot is None:
        return False
    removed = False
    for _name, xref in list(slot.entries.items()):
        if xref in target_xrefs or xref in visited:
            continue
        if document.xref_get_key(xref, "Subtype") != ("name", "/Form"):
            continue
        visited.add(xref)
        if _strip_target_images(document, page, xref, target_xrefs, visited):
            removed = True
    direct_names = [name for name, xref in slot.entries.items() if xref in target_xrefs]
    if not direct_names:
        return removed
    for stream_xref in _container_stream_xrefs(document, page, container_xref):
        try:
            data = document.xref_stream(stream_xref)
        except Exception:
            continue
        updated = data
        for name in direct_names:
            token = ("/" + name).encode("latin-1")
            updated = re.sub(re.escape(token) + rb"\s+Do\b", b"", updated)
        if updated != data:
            document.update_stream(stream_xref, updated)
    remaining = {name: xref for name, xref in slot.entries.items() if name not in direct_names}
    _write_xobject_slot(document, slot, remaining)
    return True


def _delete_image_hits(
    document,
    page,
    bboxes: list[tuple[float, float, float, float]],
) -> list[tuple[float, float, float, float]]:
    """按 bbox 精确移除绘制水印图片的 Do 指令，返回未能匹配的 bbox。

    不走 `page.delete_image`（只把图片替换成 1×1 透明占位图），也不走白底 redaction
    （会在下方整页扫描底图上挖出白斑）；直接删引用可保持底图连续。
    """
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    pymupdf = load_pymupdf()
    remaining: list[tuple[float, float, float, float]] = []
    removed_xrefs: set[int] = set()
    for bbox in bboxes:
        target = pymupdf.Rect(*bbox)
        matched_xrefs: set[int] = set()
        for image in page.get_images(full=True):
            xref = image[0]
            if len(image) > 3 and image[2] <= 1 and image[3] <= 1:
                continue
            for rect in page.get_image_rects(xref):
                if (
                    abs(rect.x0 - target.x0) <= 0.6
                    and abs(rect.y0 - target.y0) <= 0.6
                    and abs(rect.x1 - target.x1) <= 0.6
                    and abs(rect.y1 - target.y1) <= 0.6
                ):
                    matched_xrefs.add(xref)
                    break
        removed = bool(matched_xrefs)
        for xref in matched_xrefs - removed_xrefs:
            if _strip_target_images(document, page, page.xref, {xref}, set()):
                removed_xrefs.add(xref)
            else:
                removed = False
        if not removed:
            remaining.append(bbox)
    return remaining


def remove_auto_watermarks(
    sources: Sequence[Path],
    target: Path,
    min_pages: int | None = None,
    max_width_ratio: float = 0.35,
    max_height_ratio: float = 0.2,
) -> tuple[int, int]:
    """删除文字水印与图片水印，返回 (文字命中数, 图片命中数)。"""
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    from .pdf_io import open_pdf_document

    pymupdf = load_pymupdf()
    document = open_pdf_document(sources[0])
    try:
        text_hits = detect_text_watermarks(document, min_pages)
        image_hits = detect_image_watermarks(
            document, min_pages or 2, max_width_ratio, max_height_ratio
        )
        if not text_hits and not image_hits:
            return (0, 0)
        for index in sorted(set(text_hits) | set(image_hits)):
            page = document[index]
            leftover_images = _delete_image_hits(document, page, image_hits.get(index, []))
            for bbox in text_hits.get(index, []):
                page.add_redact_annot(pymupdf.Rect(*bbox), fill=(1, 1, 1))
            if text_hits.get(index):
                page.apply_redactions()
            if leftover_images:
                for bbox in leftover_images:
                    page.add_redact_annot(pymupdf.Rect(*bbox), fill=(1, 1, 1))
                page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_REMOVE)
        document.save(str(target), garbage=4, deflate=True)
        return (
            sum(len(item) for item in text_hits.values()),
            sum(len(item) for item in image_hits.values()),
        )
    finally:
        document.close()
