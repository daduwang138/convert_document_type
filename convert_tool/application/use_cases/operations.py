from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Sequence
from uuid import uuid4

from convert_tool.domain.exceptions import (
    InvalidOperationInputError,
    StorageError,
    UnsupportedOperationError,
)
from convert_tool.domain.ports import FileStorage, OperationCatalog, OperationRunner
from convert_tool.domain.value_objects import (
    FileFormat,
    OperationCapability,
    OperationType,
)

from ..dto import SourceContent
from ..upload import store_uploads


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
        )


class ListOperationsUseCase:
    def __init__(self, catalog: OperationCatalog) -> None:
        self._catalog = catalog

    def execute(self) -> tuple[OperationSnapshot, ...]:
        return tuple(
            OperationSnapshot.from_capability(item)
            for item in self._catalog.capabilities()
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
        self, operation: OperationType, sources: Sequence[SourceContent]
    ) -> tuple[Path, str]:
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
        target = self._storage.allocate_result(uuid4().hex, capability.result_format)
        try:
            paths = [self._storage.path_of(document) for document in documents]
            self._runner.run(operation, paths, target)
            if not target.exists() or target.stat().st_size == 0:
                raise StorageError("操作未生成有效结果文件")
        except Exception:
            target.unlink(missing_ok=True)
            raise
        finally:
            for document in documents:
                self._storage.discard(document)
        return target, capability.result_name
