"""扫描件 PDF 的 OCR 回退：把识别出的逐页文本交给具体写出器。"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from convert_tool.domain.ports import OcrEngine
from convert_tool.domain.value_objects import OcrLine, OcrPage
from convert_tool.infrastructure.ocr.quality import DEFAULT_THRESHOLD
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage

from .contracts import ConversionContext

PageLines = tuple[str, ...]


def recognize_pages(
    context: ConversionContext,
    engine: OcrEngine,
    storage: LocalFileStorage,
    on_page: Callable[[int, int], None] | None = None,
) -> tuple[OcrPage, ...]:
    """登记源文件 → OCR → 回收，返回带坐标与置信度的逐页结果。

    `on_page(已完成页数, 总页数)` 用于进度上报（扫描件 OCR 是最慢的路径，
    229 页样本约需 16 分钟，没有进度用户会以为卡死）。引擎未实现该回调时
    由适配层降级调用，进度不是硬性依赖。
    """
    context.abort_if_requested()
    with context.source_path.open("rb") as stream:
        source = storage.store_upload(context.source_path.name, stream)
    try:
        if on_page is None:
            pages = engine.recognize(source)
        else:
            from convert_tool.domain.compat import accepts_keyword

            if accepts_keyword(engine.recognize, "on_page"):
                pages = engine.recognize(source, on_page=on_page)
            else:
                pages = engine.recognize(source)
    finally:
        storage.discard(source)

    context.abort_if_requested()
    return pages


def recognize_lines(
    context: ConversionContext, engine: OcrEngine, storage: LocalFileStorage
) -> tuple[PageLines, ...]:
    """登记源文件 → OCR → 回收，返回每页按阅读顺序排好的非空文本行。"""
    pages = recognize_pages(context, engine, storage)
    return tuple(tuple(item.text for item in ordered_page_boxes(page)) for page in pages)


def ordered_page_boxes(page: OcrPage) -> tuple[Any, ...]:
    """按阅读顺序返回该页的 OCR 行（`OcrLine`）。

    OCR 引擎返回的是「识别顺序」，双栏扫描件会左右栏交错（`左1 右1 左2 右2`）。
    这里复用 PDF 侧的栏级排序（`reading_order.order_blocks`）：按左边缘双峰切栏、
    跨栏元素（标题/页脚）单独归位，再栏内按 y 排序。

    只在该页**所有非空行都有 bbox** 且至少 4 行时才排序——缺坐标时无法判断栏位，
    保持引擎顺序比乱排更安全；行数太少时切栏统计没有意义。

    还有一道自保护：排序结果必须**不增加左边缘回跳**（行首 x 大幅左移的次数）。
    报纸这类 4–5 栏版面（`公开-统计公报75周年` 实测）用两栏模型切开反而把行序搅乱
    （回跳 122 → 255），此时保留引擎顺序。
    """
    lines = tuple(line for line in page.boxes if line.text.strip())
    if len(lines) < 4 or any(line.bbox is None for line in lines):
        if lines:
            return lines
        return tuple(OcrLine(text=text) for text in page.lines if text.strip())

    from .reading_order import order_blocks

    blocks = [
        {"bbox": page.geometry.to_pdf_point(line.bbox), "_line": line}
        for line in lines
        if line.bbox is not None
    ]
    ordered = order_blocks(blocks)
    if _left_backtracks(ordered) <= _left_backtracks(blocks):
        return tuple(block["_line"] for block in ordered)
    return tuple(block["_line"] for block in blocks)


def _left_backtracks(blocks: Sequence[dict[str, Any]]) -> int:
    """统计「行首明显左移」的次数：栏序正确时该值接近栏数，交错时接近行数的一半。"""
    if not blocks:
        return 0
    width = max(float(block["bbox"][2]) for block in blocks) - min(
        float(block["bbox"][0]) for block in blocks
    )
    threshold = width * 0.15
    previous = float(blocks[0]["bbox"][0])
    count = 0
    for block in blocks[1:]:
        current = float(block["bbox"][0])
        if current < previous - threshold:
            count += 1
        previous = current
    return count


class OcrEditableDocxFallback:
    """扫描件 → 可编辑 Word：OCR 文本按页写成段落。"""

    def __init__(self, engine: OcrEngine, storage: LocalFileStorage) -> None:
        self._engine = engine
        self._storage = storage

    def convert(self, context: ConversionContext) -> None:
        from docx import Document as DocxDocument

        pages = recognize_pages(
            context,
            self._engine,
            self._storage,
            on_page=lambda done, total: context.progress(done * 100 / total if total else 100),
        )
        document = DocxDocument()
        for page in pages:
            for box in ordered_page_boxes(page):
                if box.text.strip():
                    document.add_paragraph(box.text)
        document.save(str(context.target_path))


class OcrTextFallback:
    """扫描件 → 纯文本 / Markdown：OCR 文本按页写出。

    `annotate_low_confidence=True` 时，置信度低于阈值的行前加「需复核」标记，
    便于人工核对；默认关闭，保持输出为干净正文。
    """

    def __init__(
        self,
        engine: OcrEngine,
        storage: LocalFileStorage,
        markdown: bool = False,
        annotate_low_confidence: bool = False,
        threshold: float = DEFAULT_THRESHOLD,
    ) -> None:
        self._engine = engine
        self._storage = storage
        self._markdown = markdown
        self._annotate = annotate_low_confidence
        self._threshold = threshold

    def convert(self, context: ConversionContext) -> None:
        from convert_tool.domain.exceptions import ConversionError

        pages = recognize_pages(
            context,
            self._engine,
            self._storage,
            on_page=lambda done, total: context.progress(done * 100 / total if total else 100),
        )
        blocks: list[str] = []
        low_total = 0
        for page in pages:
            lines: list[str] = []
            for box in ordered_page_boxes(page):
                text = box.text.strip()
                if not text:
                    continue
                if self._annotate and box.confidence < self._threshold:
                    low_total += 1
                    lines.append(f"[需复核 {box.confidence:.0%}] {text}")
                else:
                    lines.append(text)
            blocks.append("\n".join(lines))
        if not any(block.strip() for block in blocks):
            raise ConversionError("OCR 未识别出任何文本（图片可能过小或模糊）")
        separator = "\n\n---\n\n" if self._markdown else "\n\n"
        text = separator.join(blocks)
        if self._annotate and low_total:
            text += (
                f"\n\n【OCR 复核提示】{low_total} 行置信度低于 {self._threshold:.0%}，"
                "已加 [需复核] 标记；证件号/金额/日期请对照原件核对。"
            )
        context.target_path.write_text(text, encoding="utf-8")


class OcrHtmlFallback:
    """扫描件 → 语义 HTML：OCR 文本按页写成 `<section class="page"><p>…</p></section>`。

    与 `PdfToHtmlConverter("semantic")` 的骨架、CSS 一致（OCR 没有字号信息，不猜
    标题层级，每个识别行按阅读顺序一个 `<p>`），供无可用文本层的 PDF 兜底。
    """

    def __init__(self, engine: OcrEngine, storage: LocalFileStorage) -> None:
        self._engine = engine
        self._storage = storage

    def convert(self, context: ConversionContext) -> None:
        from html import escape

        from convert_tool.domain.exceptions import ConversionError

        from .pdf_html import _html_document

        pages = recognize_pages(
            context,
            self._engine,
            self._storage,
            on_page=lambda done, total: context.progress(done * 100 / total if total else 100),
        )
        sections: list[str] = []
        any_text = False
        for index, page in enumerate(pages):
            lines = [
                f"<p>{escape(box.text.strip())}</p>"
                for box in ordered_page_boxes(page)
                if box.text.strip()
            ]
            if lines:
                any_text = True
            sections.append(
                f'<section class="page" data-page="{index + 1}">\n'
                + "\n".join(lines)
                + "\n</section>"
            )
        if not any_text:
            raise ConversionError("OCR 未识别出任何文本（图片可能过小或模糊）")
        context.target_path.write_text(
            _html_document(context.source_path.stem, sections), encoding="utf-8"
        )


class OcrEditablePptxFallback:
    """扫描件 → 可编辑 PPT：OCR 文本按页写成一页一张幻灯片的文本框。"""

    def __init__(self, engine: OcrEngine, storage: LocalFileStorage) -> None:
        self._engine = engine
        self._storage = storage

    def convert(self, context: ConversionContext) -> None:
        from pptx import Presentation
        from pptx.util import Inches, Pt

        pages = recognize_lines(context, self._engine, self._storage)
        presentation = Presentation()
        blank = presentation.slide_layouts[6]
        for lines in pages:
            slide = presentation.slides.add_slide(blank)
            if not lines:
                continue
            box = slide.shapes.add_textbox(Inches(0.8), Inches(0.6), Inches(11.7), Inches(6.2))
            frame = box.text_frame
            frame.word_wrap = True
            for index, line in enumerate(lines):
                paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
                paragraph.text = line
                paragraph.font.size = Pt(16)
        presentation.save(str(context.target_path))
