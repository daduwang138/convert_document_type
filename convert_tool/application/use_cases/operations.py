from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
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

from ..dto import OperationSnapshot, SourceContent
from ..upload import UploadPolicy, store_uploads

logger = logging.getLogger(__name__)


class ListOperationsUseCase:
    def __init__(self, catalog: OperationCatalog) -> None:
        self._catalog = catalog

    def execute(self) -> tuple[OperationSnapshot, ...]:
        return tuple(
            OperationSnapshot.from_capability(item) for item in self._catalog.capabilities()
        )


def ensure_operation_accepts(capability: OperationCapability, filenames: Sequence[str]) -> None:
    """操作请求的统一准入校验：可用性、文件数、格式白名单。

    HTTP 用例与 CLI 共用同一实现，保证所有入口执行同一套业务规则。
    """
    if not capability.available:
        raise UnsupportedOperationError(capability.reason or "该操作当前不可用")
    count = len(filenames)
    if count < capability.min_files or (
        capability.max_files is not None and count > capability.max_files
    ):
        upper = capability.max_files if capability.max_files is not None else "不限"
        raise InvalidOperationInputError(
            f"{capability.label} 需要 {capability.min_files}–{upper} 个文件，实际 {count} 个"
        )
    if capability.accepted_formats:
        allowed = "/".join(capability.accepted_formats)
        for name in filenames:
            file_format = FileFormat.from_filename(name)
            if file_format.value not in capability.accepted_formats:
                raise InvalidOperationInputError(
                    f"{capability.label} 只接受 {allowed} 文件，收到 {name}"
                )


class RunDocumentOperationUseCase:
    def __init__(
        self,
        catalog: OperationCatalog,
        runner: OperationRunner,
        storage: FileStorage,
        upload_policy: UploadPolicy | None = None,
    ) -> None:
        self._catalog = catalog
        self._runner = runner
        self._storage = storage
        self._upload_policy = upload_policy

    def execute(
        self,
        operation: OperationType,
        sources: Sequence[SourceContent],
        params: Mapping[str, str] | None = None,
    ) -> tuple[BlobRef, str]:
        capability = self._catalog.require(operation)
        ensure_operation_accepts(capability, [item.name for item in sources])

        documents = store_uploads(self._storage, sources, self._upload_policy)
        logger.debug(
            "operation_start operation=%s files=%d params=%s",
            operation.value,
            len(sources),
            ",".join(sorted((params or {}).keys())) or "-",
        )
        ref: BlobRef | None = None
        try:
            ref = self._storage.allocate_result(uuid4().hex, capability.result_format)
            self._runner.run(operation, documents, ref, params)
            self._storage.validate_result(ref)
        except Exception:
            if ref is not None:
                self._storage.release_result(ref)
            raise
        finally:
            for document in documents:
                self._storage.discard(document)
        logger.debug("operation_done operation=%s files=%d", operation.value, len(sources))
        return ref, capability.result_name
