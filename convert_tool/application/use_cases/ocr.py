from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from uuid import uuid4

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.domain.ports import (
    DocumentAnalyzer,
    FileStorage,
    OcrEngine,
    SearchableDocumentWriter,
    UploadStore,
)
from convert_tool.domain.value_objects import BlobRef, FileFormat, RegionKind

from ..dto import SourceContent
from ..upload import UploadPolicy, store_uploads
from .ocr_kernel import OcrRecognitionKernel, OcrRequestPolicy, bind_engine

_PREVIEW_TEXT_CHARS = 80
_PREVIEW_ITEMS = 5


@dataclass(frozen=True)
class DocumentAnalysisSnapshot:
    page_count: int
    text_pages: int
    scanned_pages: int
    block_count: int
    needs_ocr: bool
    preview: tuple[str, ...]
    region_counts: dict[str, int] = field(default_factory=dict)
    formula_notes: tuple[str, ...] = ()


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
    def __init__(
        self,
        storage: UploadStore,
        analyzer: DocumentAnalyzer,
        upload_policy: UploadPolicy | None = None,
    ) -> None:
        self._storage = storage
        self._analyzer = analyzer
        self._upload_policy = upload_policy

    def execute(self, sources: Sequence[SourceContent]) -> DocumentAnalysisSnapshot:
        if len(sources) != 1:
            raise InvalidOperationInputError("文档分析一次只处理一个文件")
        documents = store_uploads(self._storage, sources, self._upload_policy)
        try:
            analysis = self._analyzer.analyze(documents[0])
            preview = tuple(
                block.text[:_PREVIEW_TEXT_CHARS] for block in analysis.blocks if block.text
            )[:_PREVIEW_ITEMS]
            counts: dict[str, int] = {}
            for region in analysis.regions:
                key = region.kind.value
                counts[key] = counts.get(key, 0) + 1
            formula_notes = tuple(
                f"第 {region.page + 1} 页 {region.note}"
                for region in analysis.regions
                if region.kind is RegionKind.FORMULA
            )[:_PREVIEW_ITEMS]
            return DocumentAnalysisSnapshot(
                page_count=analysis.page_count,
                text_pages=analysis.text_pages,
                scanned_pages=analysis.scanned_pages,
                block_count=len(analysis.blocks),
                needs_ocr=analysis.needs_ocr,
                preview=preview,
                region_counts=dict(counts),
                formula_notes=formula_notes,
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
        analyzer: DocumentAnalyzer,
        min_confidence: float = 0.6,
        upload_policy: UploadPolicy | None = None,
    ) -> None:
        self._storage = storage
        self._engine = engine
        self._upload_policy = upload_policy
        self._kernel = OcrRecognitionKernel(analyzer, engine, writer, min_confidence)

    def execute(self, sources: Sequence[SourceContent], target: FileFormat) -> tuple[BlobRef, str]:
        engine = bind_engine(self._engine)
        OcrRequestPolicy.validate(engine.status, sources, target)
        documents = store_uploads(self._storage, sources, self._upload_policy)
        document = documents[0]
        ref: BlobRef | None = None
        try:
            ref = self._storage.allocate_result(uuid4().hex, target)
            self._kernel.run(document, ref, target, engine=engine)
            self._storage.validate_result(ref)
        except Exception:
            if ref is not None:
                self._storage.release_result(ref)
            raise
        finally:
            self._storage.discard(document)
        return ref, f"ocr_result.{target.value}"
