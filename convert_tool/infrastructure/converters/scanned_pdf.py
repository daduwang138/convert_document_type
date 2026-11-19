"""扫描件 PDF → 可编辑 DOCX：用 OCR 文本按页重建，不做版面还原。"""
from __future__ import annotations

from convert_tool.domain.ports import OcrEngine
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage

from .contracts import ConversionContext


class OcrEditableDocxFallback:
    """扫描件回退器：OCR 识别每页文本，写成可编辑的 Word 段落。

    有文本层的 PDF 不走这里（由 PdfToDocxConverter 用 pdf2docx 保留排版）。
    """

    def __init__(self, engine: OcrEngine, storage: LocalFileStorage) -> None:
        self._engine = engine
        self._storage = storage

    def convert(self, context: ConversionContext) -> None:
        from docx import Document as DocxDocument

        # 不假设 source_path 位于 storage 内：显式登记一份，OCR 后回收。
        with context.source_path.open("rb") as stream:
            source = self._storage.store_upload(context.source_path.name, stream)
        try:
            pages = self._engine.recognize(source)
        finally:
            self._storage.discard(source)

        document = DocxDocument()
        for page in pages:
            context.abort_if_requested()
            for line in page.lines:
                if line.strip():
                    document.add_paragraph(line)
        document.save(str(context.target_path))
