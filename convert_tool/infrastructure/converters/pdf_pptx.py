"""PDF → 可编辑 PPT：有文本层时按坐标重建文本，扫描件交给 OCR 回退。

保真策略：
- 幻灯片尺寸跟随源 PDF 页面尺寸，不再强行拉伸成 16:9；
- 文本按行输出为可编辑文本框，保留字号、颜色、字体族、粗体/斜体与原始坐标；
- 页面上的图片与矢量图形在擦除原文字后按页渲染为背景图，保证图表/表格线/图片位置不丢；
- 纯文字页不生成背景图，文件体积小且文字完全可编辑。
"""

from __future__ import annotations

import io
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from convert_tool.domain.exceptions import ConversionError
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

from .contracts import ConversionContext, ScannedPdfFallback
from .input_guard import guard_pdf
from .pdf_font_map import map_font
from .text_layer import has_usable_text_layer
from .xml_text import xml_safe

_pymupdf = load_pymupdf
logger = logging.getLogger(__name__)

_EMU_PER_PT = 12700
# PowerPoint 幻灯片最大 56 英寸（4032 pt）。
_MAX_SLIDE_PT = 4032.0
# 背景图渲染倍率（72 dpi × 2 = 144 dpi）与 JPEG 质量。
_BACKGROUND_ZOOM = 2.0
_BACKGROUND_QUALITY = 85
# PyMuPDF span flags：bit 1 斜体、bit 4 粗体。
_FLAG_ITALIC = 1 << 1
_FLAG_BOLD = 1 << 4


@dataclass(frozen=True)
class _Span:
    text: str
    font: str
    size: float
    color: int
    flags: int


@dataclass(frozen=True)
class _Line:
    bbox: tuple[float, float, float, float]
    spans: tuple[_Span, ...]


def _pt_to_emu(value: float) -> int:
    return int(round(value * _EMU_PER_PT))


def _extract_text_lines(page: Any) -> list[_Line]:
    lines: list[_Line] = []
    payload = page.get_text("dict")
    for block in payload.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            spans = tuple(
                _Span(
                    text=str(span.get("text", "")),
                    font=str(span.get("font", "")),
                    size=float(span.get("size", 11.0)),
                    color=int(span.get("color", 0)),
                    flags=int(span.get("flags", 0)),
                )
                for span in line.get("spans", [])
                if str(span.get("text", ""))
            )
            if not spans or not "".join(span.text for span in spans).strip():
                continue
            raw = line.get("bbox", (0.0, 0.0, 0.0, 0.0))
            bbox = (float(raw[0]), float(raw[1]), float(raw[2]), float(raw[3]))
            lines.append(_Line(bbox=bbox, spans=spans))
    return lines


def _render_text_free_background(page: Any, pymupdf: Any, lines: list[_Line]) -> bytes | None:
    """页面含图片或矢量图形时，擦除原文字后渲染为一张背景图。

    只擦文字、保留线稿与图片（`LINE_ART_NONE` / `IMAGE_NONE`），这样背景里不会出现
    与可编辑文本重叠的“重影”；纯文字页没有图形则返回 None，不生成背景。
    """
    try:
        if not page.get_drawings() and not page.get_images(full=False):
            return None
    except Exception:
        logger.debug("PDF→PPT 检测页面图形失败，跳过背景渲染", exc_info=True)
        return None
    try:
        for line in lines:
            x0, y0, x1, y1 = line.bbox
            page.add_redact_annot(pymupdf.Rect(x0 - 1.0, y0 - 1.0, x1 + 1.0, y1 + 1.0))
        page.apply_redactions(
            images=pymupdf.PDF_REDACT_IMAGE_NONE,
            graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
        )
        pixmap = page.get_pixmap(
            matrix=pymupdf.Matrix(_BACKGROUND_ZOOM, _BACKGROUND_ZOOM), alpha=False
        )
        return bytes(pixmap.tobytes("jpeg", jpg_quality=_BACKGROUND_QUALITY))
    except Exception:
        logger.debug("PDF→PPT 背景渲染失败，仅输出可编辑文本", exc_info=True)
        return None


def _add_line_textbox(
    slide: Any, line: _Line, scale: float, offset_x: float, offset_y: float
) -> None:
    from pptx.dml.color import RGBColor
    from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE
    from pptx.util import Emu, Pt

    x0, y0, x1, y1 = line.bbox
    left = _pt_to_emu(x0 * scale + offset_x)
    top = _pt_to_emu(y0 * scale + offset_y)
    width = _pt_to_emu(max(1.0, (x1 - x0) * scale + 6.0))
    height = _pt_to_emu(max(1.0, (y1 - y0) * scale + 4.0))
    box = slide.shapes.add_textbox(Emu(left), Emu(top), Emu(width), Emu(height))
    frame = box.text_frame
    frame.word_wrap = False
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.margin_left = 0
    frame.margin_right = 0
    frame.margin_top = 0
    frame.margin_bottom = 0
    frame.vertical_anchor = MSO_ANCHOR.TOP
    paragraph = frame.paragraphs[0]
    paragraph.space_before = Pt(0)
    paragraph.space_after = Pt(0)
    for span in line.spans:
        text = xml_safe(span.text)
        if not text:
            continue
        run = paragraph.add_run()
        run.text = text
        run.font.size = Pt(round(max(1.0, span.size * scale), 1))
        lowered = span.font.lower()
        run.font.bold = bool(span.flags & _FLAG_BOLD) or "bold" in lowered or "black" in lowered
        run.font.italic = (
            bool(span.flags & _FLAG_ITALIC) or "italic" in lowered or "oblique" in lowered
        )
        run.font.name = map_font(span.font)
        color = span.color & 0xFFFFFF
        run.font.color.rgb = RGBColor((color >> 16) & 0xFF, (color >> 8) & 0xFF, color & 0xFF)


class PdfToPptxConverter:
    def __init__(
        self,
        scanned_fallback: ScannedPdfFallback | None = None,
        max_pages: int = 200,
    ) -> None:
        self._scanned_fallback = scanned_fallback
        self._max_pages = max_pages

    @guard_pdf
    def convert(self, context: ConversionContext) -> None:
        if not self._has_text_layer(context.source_path):
            if self._scanned_fallback is None:
                raise ConversionError(
                    "该 PDF 是扫描件（无文本层），无法转为可编辑 PPT；请先用 OCR 或改用图片导出"
                )
            self._scanned_fallback.convert(context)
            return

        from pptx import Presentation
        from pptx.util import Emu

        pymupdf = _pymupdf()
        document = pymupdf.open(context.source_path)
        try:
            if document.page_count > self._max_pages:
                raise ConversionError(
                    f"PDF 共 {document.page_count} 页，超过单任务上限 {self._max_pages} 页；"
                    "请先拆分后再转换，或调大 CONVERT_MAX_PPTX_PAGES"
                )
            if document.page_count == 0:
                raise ConversionError("PDF 中没有任何页面，无法转换为 PPT")

            first = document[0]
            slide_w = min(max(float(first.rect.width), 72.0), _MAX_SLIDE_PT)
            slide_h = min(max(float(first.rect.height), 72.0), _MAX_SLIDE_PT)
            presentation = Presentation()
            presentation.slide_width = Emu(_pt_to_emu(slide_w))
            presentation.slide_height = Emu(_pt_to_emu(slide_h))
            blank = presentation.slide_layouts[6]

            for page in document:
                context.abort_if_requested()
                page_w = float(page.rect.width) or slide_w
                page_h = float(page.rect.height) or slide_h
                scale = min(slide_w / page_w, slide_h / page_h)
                offset_x = (slide_w - page_w * scale) / 2.0
                offset_y = (slide_h - page_h * scale) / 2.0
                lines = _extract_text_lines(page)
                background = _render_text_free_background(page, pymupdf, lines)
                slide = presentation.slides.add_slide(blank)
                if background:
                    slide.shapes.add_picture(
                        io.BytesIO(background),
                        Emu(_pt_to_emu(offset_x)),
                        Emu(_pt_to_emu(offset_y)),
                        width=Emu(_pt_to_emu(page_w * scale)),
                        height=Emu(_pt_to_emu(page_h * scale)),
                    )
                for line in lines:
                    _add_line_textbox(slide, line, scale, offset_x, offset_y)
            presentation.save(str(context.target_path))
        finally:
            document.close()

    @staticmethod
    def _has_text_layer(path: Path) -> bool:
        # 稀薄文本层（整页照片 + 十几个字）按扫描件处理，交给 OCR。
        return has_usable_text_layer(path)
