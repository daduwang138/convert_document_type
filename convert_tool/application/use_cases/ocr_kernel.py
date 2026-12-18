from __future__ import annotations

import logging
import re
from collections import Counter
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


_WATERMARK_HINTS = (
    "水印",
    "内部资料",
    "内部使用",
    "仅供",
    "机密",
    "保密",
    "样张",
    "草稿",
    "副本",
    "未授权",
    "禁止复制",
    "confidential",
    "draft",
    "sample",
    "watermark",
    "demo",
)


def _page_alert_notes(pages: Sequence[OcrPage]) -> list[str]:
    """汇总引擎页级提示（红章等）与疑似水印重复文字，供阶段消息提示人工核对。"""
    notes: list[str] = []
    for page in pages:
        page_no = page.page + 1
        for notice in page.notices:
            notes.append(f"第 {page_no} 页{notice}")
        raw_lines = [line.text for line in page.boxes] or list(page.lines)
        normalized = [
            re.sub(r"\s+", "", text or "").lower()
            for text in raw_lines
            if text and any(char.isalpha() for char in text)
        ]
        counts = Counter(text for text in normalized if len(text) >= 2)
        flagged = [
            f"「{text[:12]}」×{count}"
            for text, count in counts.items()
            if count >= 3 and (count >= 6 or any(hint in text for hint in _WATERMARK_HINTS))
        ]
        if flagged:
            notes.append(
                f"第 {page_no} 页检测到疑似水印重复文字 {'、'.join(flagged[:3])}，"
                "可能覆盖正文，建议人工核对"
            )
    return notes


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
        note_parts: list[str] = []
        if low_confidence:
            note_parts.append(
                f"{low_confidence} 行低于置信度阈值 {self._min_confidence:.2f}，建议人工校对"
            )
            logger.info(
                "ocr_low_confidence count=%d threshold=%.2f",
                low_confidence,
                self._min_confidence,
            )
        alert_notes = _page_alert_notes(pages)
        if alert_notes:
            note_parts.extend(alert_notes)
            logger.info("ocr_page_notice count=%d", len(alert_notes))
        review_note = "；".join(note_parts)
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
