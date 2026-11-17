from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from convert_tool.domain.exceptions import (
    ConversionError,
    InvalidOperationInputError,
    OcrUnavailableError,
)
from convert_tool.domain.ports import (
    DocumentAnalyzer,
    OcrEngine,
    SearchableDocumentWriter,
    SnapshottingOcrEngine,
)
from convert_tool.domain.value_objects import (
    BlobRef,
    Document,
    DocumentAnalysis,
    FileFormat,
    OcrPage,
    OcrStatus,
)

from ..dto import SourceContent

logger = logging.getLogger(__name__)

StageStart = Callable[[str], None]
StageComplete = Callable[[str, str], None]


def bind_engine(engine: OcrEngine) -> OcrEngine:
    """把一次业务操作固定到具体引擎实例；支持运行时刷新的引擎返回其快照。"""
    if isinstance(engine, SnapshottingOcrEngine):
        return engine.snapshot()
    return engine


class OcrRequestPolicy:
    @staticmethod
    def validate(
        status: OcrStatus,
        sources: Sequence[SourceContent],
        target: FileFormat,
        label: str = "OCR",
    ) -> None:
        if not status.available:
            raise OcrUnavailableError(status.reason)
        if len(sources) != 1:
            raise InvalidOperationInputError(f"{label}一次只处理一个 PDF 文件")
        if FileFormat.from_filename(sources[0].name).value != "pdf":
            raise InvalidOperationInputError(f"{label}目前只接受 PDF 文件")
        if target.value not in ("pdf", "txt"):
            raise InvalidOperationInputError("OCR 只支持输出 pdf / txt")


@dataclass(frozen=True)
class OcrOutcome:
    analysis: DocumentAnalysis
    pages: tuple[OcrPage, ...]
    low_confidence: int
    review_note: str


class OcrRecognitionKernel:
    def __init__(
        self,
        analyzer: DocumentAnalyzer,
        engine: OcrEngine,
        writer: SearchableDocumentWriter,
        min_confidence: float = 0.6,
    ) -> None:
        self._analyzer = analyzer
        self._engine = engine
        self._writer = writer
        self._min_confidence = min_confidence

    def run(
        self,
        document: Document,
        ref: BlobRef,
        target: FileFormat,
        *,
        engine: OcrEngine | None = None,
        on_start: StageStart | None = None,
        on_complete: StageComplete | None = None,
    ) -> OcrOutcome:
        if on_start:
            on_start("detect")
        analysis = self._analyzer.analyze(document)
        if analysis.page_count == 0:
            raise ConversionError("PDF 中没有可处理的页面")
        if on_complete:
            on_complete("detect", "")

        if on_start:
            on_start("recognize")
        pages = (engine or self._engine).recognize(document)
        low_confidence = sum(
            1 for page in pages for line in page.boxes if line.confidence < self._min_confidence
        )
        review_note = (
            f"{low_confidence} 行低于置信度阈值 {self._min_confidence:.2f}，建议人工校对"
            if low_confidence
            else ""
        )
        if low_confidence:
            logger.info(
                "ocr_low_confidence count=%d threshold=%.2f",
                low_confidence,
                self._min_confidence,
            )
        if on_complete:
            on_complete("recognize", review_note)

        if on_start:
            on_start("write")
        self._writer.write(document, pages, ref, target)
        if on_complete:
            on_complete("write", "")
        return OcrOutcome(
            analysis=analysis,
            pages=pages,
            low_confidence=low_confidence,
            review_note=review_note,
        )
