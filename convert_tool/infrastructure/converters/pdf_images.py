"""提取 PDF 页面内嵌图片为 data URI，供 PDF→HTML / XML 共用。"""

from __future__ import annotations

import base64
import logging
from typing import Any

logger = logging.getLogger(__name__)

_MIN_BOX_PT = 4.0
_MIN_PIXELS = 2
_MIME_TYPES = {"jpeg": "image/jpeg", "jpg": "image/jpeg", "png": "image/png"}


def _pixmap_png(document: Any, xref: int, smask: int | None) -> bytes | None:
    """把图片（含软蒙版/SMask）合成为 RGBA PNG 字节。"""
    import pymupdf

    try:
        pixmap = pymupdf.Pixmap(document, xref)
        if pixmap.colorspace is None or pixmap.colorspace.n not in (1, 3):
            pixmap = pymupdf.Pixmap(pymupdf.csRGB, pixmap)
        if smask:
            mask = pymupdf.Pixmap(document, smask)
            pixmap = pymupdf.Pixmap(pixmap, mask)
        return bytes(pixmap.tobytes("png"))
    except Exception:
        logger.debug("PDF 图片合成 PNG 失败: xref=%s", xref, exc_info=True)
        return None


def _data_uri(document: Any, xref: int, cache: dict[int, str | None]) -> str | None:
    if xref in cache:
        return cache[xref]
    uri: str | None = None
    try:
        extracted = document.extract_image(xref)
    except Exception:
        logger.debug("PDF 图片提取失败: xref=%s", xref, exc_info=True)
        extracted = None
    if extracted:
        smask = int(extracted.get("smask") or 0) or None
        ext = str(extracted.get("ext") or "").lower()
        data = extracted.get("image")
        # 无透明蒙版的 JPEG/PNG 直接复用原始位流，避免重编码。
        if data and not smask and ext in _MIME_TYPES:
            encoded = base64.b64encode(bytes(data)).decode("ascii")
            uri = f"data:{_MIME_TYPES[ext]};base64,{encoded}"
        else:
            png = _pixmap_png(document, xref, smask)
            if png:
                uri = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    cache[xref] = uri
    return uri


def page_image_elements(page: Any) -> list[dict[str, Any]]:
    """返回页面内嵌图片元素（按绘制顺序），每项带 bbox 与 image.src data URI。

    页码/文字块共用同一坐标系；极小装饰图与软蒙版本身会被跳过，同一 xref 只编码一次。
    """
    get_info = getattr(page, "get_image_info", None)
    document = getattr(page, "parent", None)
    if get_info is None or document is None:
        return []
    try:
        infos = get_info(xrefs=True)
    except Exception:
        logger.debug("PDF 页面图片信息读取失败", exc_info=True)
        return []
    if not infos:
        return []
    try:
        rows = page.get_images(full=True)
        mask_xrefs = {
            int(row[1]) for row in rows if len(row) > 1 and isinstance(row[1], int) and row[1] > 0
        }
    except Exception:
        mask_xrefs = set()

    cache: dict[int, str | None] = {}
    elements: list[dict[str, Any]] = []
    for info in infos:
        xref = int(info.get("xref") or 0)
        if xref <= 0 or xref in mask_xrefs:
            continue
        try:
            x0, y0, x1, y1 = (float(value) for value in info.get("bbox", ()))
        except (TypeError, ValueError):
            continue
        if x1 - x0 < _MIN_BOX_PT or y1 - y0 < _MIN_BOX_PT:
            continue
        if int(info.get("width") or 0) < _MIN_PIXELS or int(info.get("height") or 0) < _MIN_PIXELS:
            continue
        src = _data_uri(document, xref, cache)
        if not src:
            continue
        elements.append(
            {
                "bbox": (x0, y0, x1, y1),
                "spans": [],
                "spanning": False,
                "image": {
                    "src": src,
                    "width": int(info.get("width") or 0),
                    "height": int(info.get("height") or 0),
                },
            }
        )
    return elements
