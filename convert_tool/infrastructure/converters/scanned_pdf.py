"""扫描件 PDF 的 OCR 回退：把识别出的逐页文本交给具体写出器。"""

from __future__ import annotations

from convert_tool.domain.ports import OcrEngine
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage

from .contracts import ConversionContext

PageLines = tuple[str, ...]


def recognize_lines(
    context: ConversionContext, engine: OcrEngine, storage: LocalFileStorage
) -> tuple[PageLines, ...]:
    """登记源文件 → OCR → 回收，返回每页的非空文本行。"""
    with context.source_path.open("rb") as stream:
        source = storage.store_upload(context.source_path.name, stream)
    try:
        pages = engine.recognize(source)
    finally:
        storage.discard(source)

    context.abort_if_requested()
    return tuple(tuple(line for line in page.lines if line.strip()) for page in pages)


class OcrEditableDocxFallback:
    """扫描件 → 可编辑 Word：OCR 文本按页写成段落。"""

    def __init__(self, engine: OcrEngine, storage: LocalFileStorage) -> None:
        self._engine = engine
        self._storage = storage

    def convert(self, context: ConversionContext) -> None:
        from docx import Document as DocxDocument

        pages = recognize_lines(context, self._engine, self._storage)
        document = DocxDocument()
        for lines in pages:
            for line in lines:
                document.add_paragraph(line)
        document.save(str(context.target_path))


class OcrTextFallback:
    """扫描件 → 纯文本 / Markdown：OCR 文本按页写出。"""

    def __init__(
        self, engine: OcrEngine, storage: LocalFileStorage, markdown: bool = False
    ) -> None:
        self._engine = engine
        self._storage = storage
        self._markdown = markdown

    def convert(self, context: ConversionContext) -> None:
        from convert_tool.domain.exceptions import ConversionError

        pages = recognize_lines(context, self._engine, self._storage)
        blocks = ["\n".join(lines) for lines in pages]
        if not any(block.strip() for block in blocks):
            raise ConversionError("OCR 未识别出任何文本（图片可能过小或模糊）")
        separator = "\n\n---\n\n" if self._markdown else "\n\n"
        context.target_path.write_text(separator.join(blocks), encoding="utf-8")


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
