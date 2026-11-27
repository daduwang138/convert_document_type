from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from uuid import uuid4

from convert_tool.domain.exceptions import (
    InvalidOperationInputError,
    UnsupportedOperationError,
)
from convert_tool.domain.ports import FileStorage, OperationCatalog, OperationRunner
from convert_tool.domain.value_objects import (
    BlobRef,
    FileFormat,
    OperationCapability,
    OperationType,
)

from ..dto import SourceContent
from ..upload import store_uploads

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class OperationSnapshot:
    operation: str
    label: str
    result_name: str
    result_format: str
    min_files: int
    max_files: int | None
    available: bool
    reason: str
    quality: str = "high"
    category: str = "其他"

    @classmethod
    def from_capability(cls, capability: OperationCapability) -> OperationSnapshot:
        return cls(
            operation=capability.operation.value,
            label=capability.label,
            result_name=capability.result_name,
            result_format=str(capability.result_format),
            min_files=capability.min_files,
            max_files=capability.max_files,
            available=capability.available,
            reason=capability.reason,
            quality=capability.quality.value,
            category=capability.category,
        )


class ListOperationsUseCase:
    def __init__(self, catalog: OperationCatalog) -> None:
        self._catalog = catalog

    def execute(self) -> tuple[OperationSnapshot, ...]:
        return tuple(
            OperationSnapshot.from_capability(item) for item in self._catalog.capabilities()
        )


class RunDocumentOperationUseCase:
    def __init__(
        self,
        catalog: OperationCatalog,
        runner: OperationRunner,
        storage: FileStorage,
    ) -> None:
        self._catalog = catalog
        self._runner = runner
        self._storage = storage

    def execute(
        self,
        operation: OperationType,
        sources: Sequence[SourceContent],
        params: Mapping[str, str] | None = None,
    ) -> tuple[BlobRef, str]:
        capability = self._catalog.require(operation)
        if not capability.available:
            raise UnsupportedOperationError(capability.reason or "该操作当前不可用")

        count = len(sources)
        if count < capability.min_files or (
            capability.max_files is not None and count > capability.max_files
        ):
            upper = capability.max_files if capability.max_files is not None else "不限"
            raise InvalidOperationInputError(
                f"{capability.label} 需要 {capability.min_files}–{upper} 个文件，实际 {count} 个"
            )

        if capability.accepted_formats:
            allowed = "/".join(capability.accepted_formats)
            for item in sources:
                file_format = FileFormat.from_filename(item.name)
                if file_format.value not in capability.accepted_formats:
                    raise InvalidOperationInputError(
                        f"{capability.label} 只接受 {allowed} 文件，收到 {item.name}"
                    )

        documents = store_uploads(self._storage, sources)
        ref = self._storage.allocate_result(uuid4().hex, capability.result_format)
        logger.debug(
            "operation_start operation=%s files=%d params=%s",
            operation.value,
            count,
            ",".join(sorted((params or {}).keys())) or "-",
        )
        try:
            self._runner.run(operation, documents, ref, params)
            self._storage.validate_result(ref)
        except Exception:
            self._storage.release_result(ref)
            raise
        finally:
            for document in documents:
                self._storage.discard(document)
        logger.debug("operation_done operation=%s files=%d", operation.value, count)
        return ref, capability.result_name
