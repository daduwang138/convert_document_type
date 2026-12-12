from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import replace

from convert_tool.domain.exceptions import (
    ConversionError,
    DomainError,
    InvalidOperationInputError,
)
from convert_tool.domain.ports import DocumentUnderstandingProvider, UploadStore
from convert_tool.domain.value_objects import FileFormat

from ..dto import DocumentUnderstandingSnapshot, SourceContent
from ..upload import UploadPolicy, store_uploads

logger = logging.getLogger(__name__)

# 只有「后端故障」才触发回退；业务/编程异常必须原样上抛，不能被静默吞掉。
_BACKEND_ERRORS = (ConversionError, OSError, TimeoutError)

# 结构化解析支持的源格式；后端通过 `formats` 声明各自处理范围。
_SUPPORTED_FORMATS = frozenset({"pdf", "docx"})


class ParseDocumentUseCase:
    """按注册顺序尝试可插拔解析后端，失败自动回退并保留回退提示。"""

    def __init__(
        self,
        storage: UploadStore,
        providers: Sequence[DocumentUnderstandingProvider],
        upload_policy: UploadPolicy | None = None,
    ) -> None:
        self._storage = storage
        self._providers = tuple(providers)
        self._upload_policy = upload_policy

    def execute(self, sources: Sequence[SourceContent]) -> DocumentUnderstandingSnapshot:
        if len(sources) != 1:
            raise InvalidOperationInputError("文档解析一次只处理一个文件")
        file_format = FileFormat.from_filename(sources[0].name).value
        if file_format not in _SUPPORTED_FORMATS:
            accepted = " / ".join(sorted(_SUPPORTED_FORMATS))
            raise InvalidOperationInputError(
                f"文档解析只接受 {accepted} 文件，收到 {sources[0].name}"
            )
        active = [
            item for item in self._providers if item.available and file_format in item.formats
        ]
        if not active:
            raise DomainError(f"当前没有可用的 {file_format.upper()} 解析后端")

        documents = store_uploads(self._storage, sources, self._upload_policy or UploadPolicy())
        document = documents[0]
        try:
            last_error: Exception | None = None
            for provider in active:
                try:
                    result = provider.parse(document)
                except _BACKEND_ERRORS as error:
                    last_error = error
                    logger.warning(
                        "文档解析后端 %s 失败，准备回退",
                        provider.name,
                        extra={"code": "understanding_backend_failed"},
                    )
                    continue
                snapshot = DocumentUnderstandingSnapshot.from_result(result)
                if last_error is not None:
                    snapshot = replace(
                        snapshot,
                        warnings=snapshot.warnings
                        + (
                            f"上游解析后端失败，已回退到 {result.provider}："
                            f"{type(last_error).__name__}",
                        ),
                    )
                return snapshot
            logger.warning("所有文档解析后端均失败", extra={"code": "understanding_all_failed"})
            raise DomainError("所有文档解析后端均失败，请检查配置或稍后重试")
        finally:
            self._storage.discard(document)
