from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Sequence
from uuid import uuid4

from convert_tool.domain.exceptions import (
    InvalidOperationInputError,
    OcrUnavailableError,
)
from convert_tool.domain.ports import (
    DocumentAnalyzer,
    FileStorage,
    OcrEngine,
    SearchableDocumentWriter,
)
from convert_tool.domain.value_objects import FileFormat

from ..dto import SourceContent
from ..upload import store_uploads


@dataclass(frozen=True)
class DocumentAnalysisSnapshot:
    page_count: int
    text_pages: int
    scanned_pages: int
    block_count: int
    needs_ocr: bool
    preview: tuple[str, ...]


@dataclass(frozen=True)
class OcrStatusSnapshot:
    engine: str
    available: bool
    reason: str


class ListOcrStatusUseCase:
    def __init__(self, engine: OcrEngine) -> None:
        self._engine = engine

    def execute(self) -> OcrStatusSnapshot:
        status = self._engine.status
        return OcrStatusSnapshot(
            engine=status.engine,
            available=status.available,
            reason=status.reason,
        )


class AnalyzeDocumentUseCase:
    def __init__(self, storage: FileStorage, analyzer: DocumentAnalyzer) -> None:
        self._storage = storage
        self._analyzer = analyzer

    def execute(self, sources: Sequence[SourceContent]) -> DocumentAnalysisSnapshot:
        if len(sources) != 1:
            raise InvalidOperationInputError("文档分析一次只处理一个文件")
        documents = store_uploads(self._storage, sources)
        try:
            analysis = self._analyzer.analyze(self._storage.path_of(documents[0]))
            preview = tuple(
                block.text[:80] for block in analysis.blocks if block.text
            )[:5]
            return DocumentAnalysisSnapshot(
                page_count=analysis.page_count,
                text_pages=analysis.text_pages,
                scanned_pages=analysis.scanned_pages,
                block_count=len(analysis.blocks),
                needs_ocr=analysis.needs_ocr,
                preview=preview,
            )
        finally:
            for document in documents:
                self._storage.discard(document)


class RunOcrUseCase:
    def __init__(
        self,
        storage: FileStorage,
        engine: OcrEngine,
        writer: SearchableDocumentWriter,
    ) -> None:
        self._storage = storage
        self._engine = engine
        self._writer = writer

    def execute(
        self, sources: Sequence[SourceContent], target: FileFormat
    ) -> tuple[Path, str]:
        status = self._engine.status
        if not status.available:
            raise OcrUnavailableError(status.reason)
        if len(sources) != 1:
            raise InvalidOperationInputError("OCR 一次只处理一个 PDF 文件")
        if FileFormat.from_filename(sources[0].name).value != "pdf":
            raise InvalidOperationInputError("OCR 目前只接受 PDF 文件")
        if target.value not in ("pdf", "txt"):
            raise InvalidOperationInputError("OCR 只支持输出 pdf / txt")

        documents = store_uploads(self._storage, sources)
        source_path = self._storage.path_of(documents[0])
        result_path = self._storage.allocate_result(uuid4().hex, target)
        try:
            pages = self._engine.recognize(source_path)
            self._writer.write(source_path, pages, result_path, target)
            self._storage.validate_result(result_path)
        except Exception:
            self._storage.release_result(result_path)
            raise
        finally:
            for document in documents:
                self._storage.discard(document)
        return result_path, f"ocr_result.{target.value}"
