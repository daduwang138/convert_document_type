"""扫描件 PDF 的 OCR 回退：把识别出的逐页文本交给具体写出器。"""

from __future__ import annotations

from collections.abc import Callable

from convert_tool.domain.ports import OcrEngine
from convert_tool.domain.value_objects import OcrPage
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
    """登记源文件 → OCR → 回收，返回每页的非空文本行。"""
    pages = recognize_pages(context, engine, storage)
    return tuple(tuple(line for line in page.lines if line.strip()) for page in pages)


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
            for line in page.lines:
                if line.strip():
                    document.add_paragraph(line)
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
            for line in page.lines:
                if line.strip():
                    lines.append(line)
            if self._annotate and page.boxes:
                annotated: list[str] = []
                for box in page.boxes:
                    text = box.text.strip()
                    if not text:
                        continue
                    if box.confidence < self._threshold:
                        low_total += 1
                        annotated.append(f"[需复核 {box.confidence:.0%}] {text}")
                    else:
                        annotated.append(text)
                lines = annotated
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
