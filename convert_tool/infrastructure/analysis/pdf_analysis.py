from __future__ import annotations

from pathlib import Path

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import (
    Document,
    DocumentAnalysis,
    LayoutRegion,
    RegionKind,
    TextBlock,
)

from .formula import to_latex

_MATH_SYMBOLS = frozenset(
    "∑∫√∂∞±≤≥∈∉⊆⊇∀∃→←↔⇒⇔∇∏⊗≠≈≡∝∠⊥ΓΔΘΛΠΣΦΩαβγδεθλμπσφω"
)
_STRONG_STRUCTURAL = frozenset("^_")


def _pymupdf():
    try:
        import pymupdf
        return pymupdf
    except ImportError:
        import fitz
        return fitz


def looks_like_formula(text: str) -> bool:
    """保守判定疑似公式：含数学符号 + 上下标/分式结构，且不含中文说明文字。

    txt→docx 会把命中行转成 OMML 公式对象，因此宁可漏判也不能把普通
    说明句、URL 或代码行误判，否则原本可编辑的文本会丢失。
    """
    compact = "".join(text.split())
    if not compact or len(compact) > 200:
        return False
    if any("\u4e00" <= char <= "\u9fff" for char in compact):
        return False
    symbols = sum(1 for char in compact if char in _MATH_SYMBOLS)
    if symbols == 0:
        return False
    strong = any(char in compact for char in _STRONG_STRUCTURAL) or any(
        "\u2070" <= char <= "\u209f" for char in compact
    )
    if strong or "/" in compact:
        return True
    # 无显式上下标/分式时，要求符号密集且含等号，覆盖「∑∫ α² + β² = γ²」
    return symbols >= 3 and "=" in compact


def _image_bboxes(page) -> tuple[tuple[float, float, float, float], ...]:
    """新版 PyMuPDF 的 get_text("blocks") 不再返回图片块，需按 xref 取图像矩形。"""
    try:
        rects: list[tuple[float, float, float, float]] = []
        for image in page.get_images(full=True):
            for rect in page.get_image_rects(image[0]):
                rects.append((rect.x0, rect.y0, rect.x1, rect.y1))
        return tuple(rects)
    except (AttributeError, RuntimeError, ValueError, TypeError):
        return ()


def _detect_regions(page, page_index: int) -> list[LayoutRegion]:
    rect = page.rect
    regions: list[LayoutRegion] = []
    for block in page.get_text("blocks", sort=True):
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
        if looks_like_formula(text):
            regions.append(
                LayoutRegion(
                    RegionKind.FORMULA,
                    page_index,
                    bbox,
                    confidence=0.6,
                    note=f"疑似公式，需人工校对；LaTeX 候选: {to_latex(text)}",
                )
            )

    try:
        detected = page.find_tables()
        for table in detected.tables:
            regions.append(
                LayoutRegion(RegionKind.TABLE, page_index, tuple(table.bbox))
            )
    except (AttributeError, RuntimeError, ValueError, TypeError):
        pass

    known_images = {
        region.bbox for region in regions if region.kind is RegionKind.IMAGE
    }
    for bbox in _image_bboxes(page):
        if bbox not in known_images:
            regions.append(LayoutRegion(RegionKind.IMAGE, page_index, bbox))
    return regions


class PyMuPdfDocumentAnalyzer:
    def __init__(self, storage=None) -> None:
        self._storage = storage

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
            for index in range(opened.page_count):
                page = opened[index]
                if page.get_text("text").strip():
                    text_pages += 1
                for block in page.get_text("blocks", sort=True):
                    x0, y0, x1, y1 = block[:4]
                    content = block[4]
                    is_image = (len(block) > 6 and block[6] == 1) or isinstance(
                        content, bytes
                    )
                    if is_image:
                        blocks.append(
                            TextBlock(
                                page=index,
                                text="",
                                bbox=(x0, y0, x1, y1),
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
                for bbox in _image_bboxes(page):
                    if not any(
                        block.kind == "image" and block.bbox == bbox
                        for block in blocks
                    ):
                        blocks.append(
                            TextBlock(page=index, text="", bbox=bbox, kind="image")
                        )
                regions.extend(_detect_regions(page, index))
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
