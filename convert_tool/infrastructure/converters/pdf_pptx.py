"""PDF → 可编辑 PPT：有文本层时按坐标重建文本，扫描件交给 OCR 回退。"""

from __future__ import annotations

from pathlib import Path

from convert_tool.domain.exceptions import ConversionError
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

from .contracts import ConversionContext, ScannedPdfFallback
from .input_guard import guard_pdf
from .text_layer import has_usable_text_layer
from .xml_text import xml_safe

_pymupdf = load_pymupdf

# 一页 PDF 的坐标系（pt）映射到 16:9 幻灯片（13.333 × 7.5 英寸）。
_SLIDE_W_PT = 960.0
_SLIDE_H_PT = 540.0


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
        from pptx.util import Emu, Pt

        pymupdf = _pymupdf()
        document = pymupdf.open(context.source_path)
        try:
            if document.page_count > self._max_pages:
                raise ConversionError(
                    f"PDF 共 {document.page_count} 页，超过单任务上限 {self._max_pages} 页；"
                    "请先拆分后再转换，或调大 CONVERT_MAX_PPTX_PAGES"
                )
            presentation = Presentation()
            presentation.slide_width = Emu(int(_SLIDE_W_PT * 12700))
            presentation.slide_height = Emu(int(_SLIDE_H_PT * 12700))
            blank = presentation.slide_layouts[6]
            for page in document:
                context.abort_if_requested()
                slide = presentation.slides.add_slide(blank)
                page_rect = page.rect
                sx = _SLIDE_W_PT / page_rect.width if page_rect.width else 1.0
                sy = _SLIDE_H_PT / page_rect.height if page_rect.height else 1.0
                for block in page.get_text("blocks"):
                    x0, y0, x1, y1, block_text = block[:5]
                    text = xml_safe(block_text)
                    if not text.strip():
                        continue
                    box = slide.shapes.add_textbox(
                        Emu(int(x0 * sx * 12700)),
                        Emu(int(y0 * sy * 12700)),
                        Emu(int(max(1.0, x1 - x0) * sx * 12700)),
                        Emu(int(max(1.0, y1 - y0) * sy * 12700)),
                    )
                    frame = box.text_frame
                    frame.word_wrap = True
                    for index, line in enumerate(text.splitlines()):
                        paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
                        paragraph.text = line
                        paragraph.font.size = Pt(11)
            presentation.save(str(context.target_path))
        finally:
            document.close()

    @staticmethod
    def _has_text_layer(path: Path) -> bool:
        # 稀薄文本层（整页照片 + 十几个字）按扫描件处理，交给 OCR。
        return has_usable_text_layer(path)
