from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import BinaryIO, Protocol, TypeVar, runtime_checkable

from .entities import ConversionTask
from .value_objects import (
    ArtifactInfo,
    BlobRef,
    Capability,
    ConversionKey,
    Document,
    DocumentAnalysis,
    FileFormat,
    OcrPage,
    OcrStatus,
    OperationCapability,
    OperationType,
)

T = TypeVar("T")


class CapabilityCatalog(Protocol):
    def find(self, key: ConversionKey) -> Capability | None: ...

    def capabilities(self) -> Sequence[Capability]: ...


class ConversionRunner(Protocol):
    def run(
        self,
        task: ConversionTask,
        on_progress: Callable[[int], None] | None = None,
        on_artifact: Callable[[ArtifactInfo], None] | None = None,
    ) -> Document: ...


class UploadStore(Protocol):
    def store_upload(self, name: str, content: BinaryIO) -> Document: ...

    def read_bytes(self, document: Document) -> bytes: ...

    def discard(self, document: Document) -> None: ...

    def exists(self, document: Document) -> bool: ...


class ResultStore(Protocol):
    def allocate_result(self, task_id: str, target: FileFormat) -> BlobRef: ...

    def publish_result(self, task_id: str, source_name: str, target: FileFormat) -> Document: ...

    def validate_result(self, ref: BlobRef) -> None: ...

    def release_result(self, ref: BlobRef) -> None: ...


class BlobCleaner(Protocol):
    def purge_stale(self, max_age_seconds: float, protected_ids: set[str] | None = None) -> int: ...


class FileStorage(UploadStore, ResultStore, BlobCleaner, Protocol):
    pass


class ArchiveWriter(Protocol):
    def write(self, documents: Sequence[Document]) -> tuple[BinaryIO, str]: ...


class TaskRepository(Protocol):
    def add(self, task: ConversionTask) -> None: ...

    def get(self, task_id: str) -> ConversionTask | None: ...

    def update(self, task: ConversionTask, expected_version: int | None = None) -> None: ...

    def purge(self, task_ids: Sequence[str]) -> int: ...

    def purge_terminal_versions(self, versions: Sequence[tuple[str, int]]) -> bool: ...

    def list_all(self) -> Sequence[ConversionTask]: ...

    def list_by_ids(self, task_ids: Sequence[str]) -> Sequence[ConversionTask]: ...

    def list_recent(self, limit: int) -> Sequence[ConversionTask]: ...

    def count(self) -> int: ...

    def status_counts(self) -> Mapping[str, int]: ...

    def list_active(self) -> Sequence[ConversionTask]: ...

    def terminal_versions_before(self, cutoff_ts: float) -> Sequence[tuple[str, int]]: ...

    def completed_since(self, cutoff_ts: float) -> Sequence[ConversionTask]: ...


class OperationCatalog(Protocol):
    def capabilities(self) -> Sequence[OperationCapability]: ...

    def require(self, operation: OperationType) -> OperationCapability: ...


class OperationRunner(Protocol):
    def run(
        self,
        operation: OperationType,
        documents: Sequence[Document],
        ref: BlobRef,
        params: Mapping[str, str] | None = None,
    ) -> None: ...


class FileValidator(Protocol):
    def validate(self, name: str, content: BinaryIO) -> None: ...


class ExecutionGate(Protocol):
    def acquire(self) -> None: ...

    def release(self) -> None: ...


class TaskExecutor(Protocol):
    @property
    def active(self) -> int: ...

    def run(self, work: Callable[[], T]) -> T: ...

    def deferred(self, work: Callable[[], None]) -> Callable[[], None]: ...

    def drain(self, timeout: float | None = None) -> bool: ...


class DocumentAnalyzer(Protocol):
    def analyze(self, document: Document) -> DocumentAnalysis: ...


class OcrEngine(Protocol):
    @property
    def status(self) -> OcrStatus: ...

    def recognize(
        self,
        document: Document,
        on_page: Callable[[int, int], None] | None = None,
    ) -> tuple[OcrPage, ...]:
        """识别文档；`on_page(已完成页数, 总页数)` 用于进度上报。"""
        ...


@runtime_checkable
class SnapshottingOcrEngine(OcrEngine, Protocol):
    """支持运行时刷新的引擎：可固定一次业务操作使用的具体实例，
    避免校验与执行落到不同引擎（实现由 RuntimeOcrEngine 提供）。"""

    def snapshot(self) -> OcrEngine: ...


class ImageTextOcrEngine(OcrEngine, Protocol):
    """可选 OCR 能力：对单张图片返回按行聚合的纯文本（供公式等区域级识别复用）。"""

    def recognize_image_text(self, image: bytes) -> tuple[str, ...]: ...


class SearchableDocumentWriter(Protocol):
    def write(
        self,
        document: Document,
        pages: Sequence[OcrPage],
        ref: BlobRef,
        target_format: FileFormat,
    ) -> None: ...


class FormulaRecognizer(Protocol):
    """可插拔公式识别后端：启发式 / OCR / 外部模型实现同一契约。

    `recognize` 返回 LaTeX 片段；无法识别时返回空串，由链继续尝试下一个后端。
    """

    @property
    def name(self) -> str: ...

    @property
    def available(self) -> bool: ...

    @property
    def priority(self) -> int: ...

    def recognize(self, text: str = "", image: bytes | None = None) -> str: ...
