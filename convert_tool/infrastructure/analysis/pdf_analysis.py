from __future__ import annotations

import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import (
    Document,
    DocumentAnalysis,
    LayoutRegion,
    RegionKind,
    TextBlock,
)
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

from . import formula as _formula
from .formula import to_latex
from .recognizers import FormulaRecognitionChain

_MAX_IMAGE_FORMULA_REGIONS = 8

logger = logging.getLogger(__name__)

_pymupdf = load_pymupdf


def _could_be_formula_image(
    bbox: tuple[float, float, float, float],
) -> bool:
    """公式图片通常宽而扁；正方形/竖版插图不送 OCR，省开销也降误报。"""
    width = bbox[2] - bbox[0]
    height = bbox[3] - bbox[1]
    return width >= 40 and 8 <= height <= 200 and width / max(height, 1) >= 1.5


def _region_image(
    page: Any,
    bbox: tuple[float, float, float, float],
    zoom: float = 3.0,
) -> bytes | None:
    """把版面区域裁剪渲染成 PNG，供图片公式等无文本层区域做 OCR。"""
    pymupdf = _pymupdf()
    try:
        clip = pymupdf.Rect(*bbox)
        if clip.is_empty or clip.width < 4 or clip.height < 4:
            return None
        pixmap = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip, alpha=False)
        return pixmap.tobytes("png")
    except (AttributeError, RuntimeError, ValueError, TypeError) as error:
        logger.warning(
            "图片公式区域渲染失败",
            extra={
                "code": "region_render_failed",
                "error_type": type(error).__name__,
            },
        )
        return None


def _image_bboxes(page: Any) -> tuple[tuple[float, float, float, float], ...]:
    """新版 PyMuPDF 的 get_text("blocks") 不再返回图片块，需按 xref 取图像矩形。"""
    try:
        rects: list[tuple[float, float, float, float]] = []
        for image in page.get_images(full=True):
            for rect in page.get_image_rects(image[0]):
                rects.append((rect.x0, rect.y0, rect.x1, rect.y1))
        return tuple(rects)
    except (AttributeError, RuntimeError, ValueError, TypeError):
        return ()


def _detect_regions(
    page: Any,
    page_index: int,
    formulas: FormulaRecognitionChain | None = None,
    budget: dict[str, int] | None = None,
    *,
    blocks: Sequence[Any] | None = None,
    image_bboxes: tuple[tuple[float, float, float, float], ...] | None = None,
) -> list[LayoutRegion]:
    """布局识别。`blocks` / `image_bboxes` 可由调用方传入已解析结果，避免重复解析同一页。"""
    chain = formulas or FormulaRecognitionChain()
    budget = budget if budget is not None else {"image_formulas": _MAX_IMAGE_FORMULA_REGIONS}
    rect = page.rect
    regions: list[LayoutRegion] = []
    page_blocks = blocks if blocks is not None else page.get_text("blocks", sort=True)
    for block in page_blocks:
        x0, y0, x1, y1 = block[:4]
        bbox = (x0, y0, x1, y1)
        content = block[4]
        is_image = (len(block) > 6 and block[6] == 1) or isinstance(content, bytes)
        if is_image:
            regions.append(LayoutRegion(RegionKind.IMAGE, page_index, bbox))
            continue
        if not isinstance(content, str) or not content.strip():
            continue
        text = content.strip()
        if y1 < rect.height * 0.08 or y0 > rect.height * 0.92:
            regions.append(LayoutRegion(RegionKind.HEADER_FOOTER, page_index, bbox))
        else:
            regions.append(LayoutRegion(RegionKind.TEXT, page_index, bbox))
        if _formula.looks_like_formula(text):
            latex, provider = chain.recognize(text=text)
            regions.append(
                LayoutRegion(
                    RegionKind.FORMULA,
                    page_index,
                    bbox,
                    confidence=0.6,
                    note=(
                        f"疑似公式（{provider}），需人工校对；LaTeX 候选: {latex or to_latex(text)}"
                    ),
                )
            )

    try:
        detected = page.find_tables()
        for table in detected.tables:
            regions.append(LayoutRegion(RegionKind.TABLE, page_index, tuple(table.bbox)))
    except (AttributeError, RuntimeError, ValueError, TypeError):
        pass

    known_images = {region.bbox for region in regions if region.kind is RegionKind.IMAGE}
    page_images = image_bboxes if image_bboxes is not None else _image_bboxes(page)
    for bbox in page_images:
        if bbox not in known_images:
            regions.append(LayoutRegion(RegionKind.IMAGE, page_index, bbox))

    remaining = max(0, budget["image_formulas"])
    image_regions = [
        region
        for region in regions
        if region.kind is RegionKind.IMAGE and _could_be_formula_image(region.bbox)
    ][:remaining]
    for region in image_regions:
        budget["image_formulas"] -= 1
        image = _region_image(page, region.bbox)
        if image is None:
            continue
        latex, provider = chain.recognize(image=image)
        if not latex or provider in ("heuristic", ""):
            continue
        regions.append(
            LayoutRegion(
                RegionKind.FORMULA,
                page_index,
                region.bbox,
                confidence=0.5,
                note=(f"图片公式（{provider}），需人工校对；LaTeX 候选: {latex}"),
            )
        )
    return regions


class PyMuPdfDocumentAnalyzer:
    def __init__(
        self,
        storage: Any = None,
        formulas: FormulaRecognitionChain | None = None,
    ) -> None:
        self._storage = storage
        self._formulas = formulas or FormulaRecognitionChain()

    def _resolve(self, document: Document | Path) -> Path:
        if isinstance(document, Path):
            return document
        if self._storage is None:
            raise ConversionError("文档分析缺少存储解析器")
        return self._storage.path_of(document)

    def analyze(self, document: Document) -> DocumentAnalysis:
        pymupdf = _pymupdf()
        path = self._resolve(document)
        opened = pymupdf.open(path)
        try:
            text_pages = 0
            blocks: list[TextBlock] = []
            regions: list[LayoutRegion] = []
            budget = {"image_formulas": _MAX_IMAGE_FORMULA_REGIONS}
            for index in range(opened.page_count):
                page = opened[index]
                page_blocks = page.get_text("blocks", sort=True)
                page_images = _image_bboxes(page)
                if any(
                    isinstance(block[4], str) and block[4].strip() for block in page_blocks
                ):
                    text_pages += 1
                seen_images: set[tuple[float, float, float, float]] = set()
                for block in page_blocks:
                    x0, y0, x1, y1 = block[:4]
                    content = block[4]
                    is_image = (len(block) > 6 and block[6] == 1) or isinstance(content, bytes)
                    if is_image:
                        bbox = (x0, y0, x1, y1)
                        seen_images.add(bbox)
                        blocks.append(
                            TextBlock(
                                page=index,
                                text="",
                                bbox=bbox,
                                kind="image",
                            )
                        )
                    elif isinstance(content, str) and content.strip():
                        blocks.append(
                            TextBlock(
                                page=index,
                                text=content.strip(),
                                bbox=(x0, y0, x1, y1),
                            )
                        )
                for bbox in page_images:
                    if bbox not in seen_images:
                        seen_images.add(bbox)
                        blocks.append(TextBlock(page=index, text="", bbox=bbox, kind="image"))
                regions.extend(
                    _detect_regions(
                        page,
                        index,
                        self._formulas,
                        budget,
                        blocks=page_blocks,
                        image_bboxes=page_images,
                    )
                )
            page_count = opened.page_count
        finally:
            opened.close()
        return DocumentAnalysis(
            page_count=page_count,
            text_pages=text_pages,
            scanned_pages=page_count - text_pages,
            blocks=tuple(blocks),
            regions=tuple(regions),
        )
