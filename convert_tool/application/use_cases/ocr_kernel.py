from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from convert_tool.domain.compat import accepts_keyword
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
PageProgress = Callable[[int, int], None]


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


# 相机自带水印（如「Shot on HUAWEI P50 Pro」「小米 AI 摄影」）常贴在照片底部，
# 容易被 OCR 当正文；这里只提示、不删除，避免误删包含品牌名的票据/合同正文。
_CAMERA_WATERMARK_PATTERNS = (
    re.compile(r"^\s*(?:shot on|photo by|captured with|ai camera)\b", re.IGNORECASE),
    re.compile(
        r"\b(?:huawei|honor|xiaomi|redmi|vivo|oppo|iphone|samsung|galaxy|oneplus|realme|meizu|nubia)"
        r"\s+(?:p\d|mate\s*\d|nova\s*\d|mi\s*\d|redmi\b|find\s*x\d|iphone\b|galaxy\b|sm-|[a-z]?\d)[\w\s+-]{0,24}$",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:leica|hasselblad|zeiss)\b.*\b(?:camera|photo|shot|watermark)\b", re.IGNORECASE
    ),
    re.compile(r"^\s*(?:拍摄于|摄影[:：]|相机水印|以下照片由).*"),
    re.compile(r"\bAI\s*(?:摄影|相机)\b", re.IGNORECASE),
)


def _looks_like_camera_watermark(line: str) -> bool:
    text = line.strip()
    if len(text) < 4 or len(text) > 48:
        return False
    return any(pattern.search(text) for pattern in _CAMERA_WATERMARK_PATTERNS)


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
        camera_lines = [
            text.strip() for text in raw_lines if text and _looks_like_camera_watermark(text)
        ]
        if camera_lines:
            unique = list(dict.fromkeys(camera_lines))[:3]
            notes.append(
                f"第 {page_no} 页检测到疑似相机水印行 {'、'.join(f'「{item}」' for item in unique)}，"
                "可能被当作正文保留，建议人工核对"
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
        on_page: PageProgress | None = None,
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
        pages = self._recognize(engine or self._engine, document, on_page)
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

    @staticmethod
    def _recognize(
        engine: OcrEngine, document: Document, on_page: PageProgress | None
    ) -> tuple[OcrPage, ...]:
        """识别是整个流程最慢的阶段：引擎支持页级回调时逐页上报进度并探测取消。

        `on_page` 抛出的取消异常原样穿出引擎，由调用方收敛任务；旧签名的引擎
        （不接受 `on_page`）退化为普通调用，进度与取消只在阶段边界生效。
        """
        if on_page is not None and accepts_keyword(engine.recognize, "on_page"):
            return engine.recognize(document, on_page=on_page)
        return engine.recognize(document)
