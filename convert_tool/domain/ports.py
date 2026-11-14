from __future__ import annotations

from pathlib import Path
from typing import BinaryIO, Callable, Protocol, Sequence, TypeVar

T = TypeVar("T")

from .entities import ConversionTask
from .value_objects import (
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


class CapabilityCatalog(Protocol):
    def find(self, key: ConversionKey) -> Capability | None: ...

    def capabilities(self) -> Sequence[Capability]: ...


class ConversionRunner(Protocol):
    def run(self, task: ConversionTask) -> Document: ...


class UploadStore(Protocol):
    def store_upload(self, name: str, content: BinaryIO) -> Document: ...

    def path_of(self, document: Document) -> Path: ...

    def read_bytes(self, document: Document) -> bytes: ...

    def discard(self, document: Document) -> None: ...

    def exists(self, document: Document) -> bool: ...


class ResultStore(Protocol):
    def allocate_result(self, task_id: str, target: FileFormat) -> Path: ...

    def publish_result(
        self, task_id: str, source_name: str, target: FileFormat
    ) -> Document: ...

    def validate_result(self, path: Path) -> None: ...

    def release_result(self, path: Path) -> None: ...


class BlobCleaner(Protocol):
    def purge_stale(
        self, max_age_seconds: float, protected_ids: set[str] | None = None
    ) -> int: ...


class FileStorage(UploadStore, ResultStore, BlobCleaner, Protocol):
    pass


class ArchiveWriter(Protocol):
    def write(self, documents: Sequence[Document]) -> tuple[BinaryIO, str]: ...


class TaskRepository(Protocol):
    def add(self, task: ConversionTask) -> None: ...

    def get(self, task_id: str) -> ConversionTask | None: ...

    def update(self, task: ConversionTask) -> None: ...

    def list_all(self) -> Sequence[ConversionTask]: ...


class OperationCatalog(Protocol):
    def capabilities(self) -> Sequence[OperationCapability]: ...

    def require(self, operation: OperationType) -> OperationCapability: ...


class OperationRunner(Protocol):
    def run(
        self,
        operation: OperationType,
        source_paths: Sequence[Path],
        target_path: Path,
    ) -> None: ...


class FileValidator(Protocol):
    def validate(self, name: str, content: BinaryIO) -> None: ...


class ExecutionGate(Protocol):
    def acquire(self) -> None: ...

    def release(self) -> None: ...


class TaskExecutor(Protocol):
    def run(self, work: Callable[[], T]) -> T: ...

    def deferred(self, work: Callable[[], None]) -> Callable[[], None]: ...

    def drain(self, timeout: float | None = None) -> bool: ...


class DocumentAnalyzer(Protocol):
    def analyze(self, path: Path) -> DocumentAnalysis: ...


class OcrEngine(Protocol):
    @property
    def status(self) -> OcrStatus: ...

    def recognize(self, source: Path) -> tuple[OcrPage, ...]: ...


class SearchableDocumentWriter(Protocol):
    def write(
        self,
        source: Path,
        pages: Sequence[OcrPage],
        target: Path,
        target_format: FileFormat,
    ) -> None: ...
