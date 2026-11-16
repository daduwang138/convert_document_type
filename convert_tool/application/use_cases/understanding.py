from __future__ import annotations

import logging
from dataclasses import replace
from typing import Sequence

from convert_tool.domain.exceptions import (
    ConversionError,
    DomainError,
    InvalidOperationInputError,
)

logger = logging.getLogger(__name__)

# 只有「后端故障」才触发回退；业务/编程异常必须原样上抛，不能被静默吞掉。
_BACKEND_ERRORS = (ConversionError, OSError, TimeoutError)
from convert_tool.domain.ports import DocumentUnderstandingProvider, UploadStore
from convert_tool.domain.value_objects import FileFormat

from ..dto import DocumentUnderstandingSnapshot, SourceContent
from ..upload import store_uploads


class ParseDocumentUseCase:
    """按注册顺序尝试可插拔解析后端，失败自动回退并保留回退提示。"""

    def __init__(
        self,
        storage: UploadStore,
        providers: Sequence[DocumentUnderstandingProvider],
    ) -> None:
        self._storage = storage
        self._providers = tuple(providers)

    def execute(
        self, sources: Sequence[SourceContent]
    ) -> DocumentUnderstandingSnapshot:
        if len(sources) != 1:
            raise InvalidOperationInputError("文档解析一次只处理一个 PDF 文件")
        if FileFormat.from_filename(sources[0].name).value != "pdf":
            raise InvalidOperationInputError("文档解析目前只接受 PDF 文件")
        active = [item for item in self._providers if item.available]
        if not active:
            raise DomainError("当前没有可用的文档解析后端")

        documents = store_uploads(self._storage, sources)
        document = documents[0]
        try:
            last_error: Exception | None = None
            for provider in active:
                try:
                    result = provider.parse(document)
                except _BACKEND_ERRORS as error:
                    last_error = error
                    logger.warning(
                        "文档解析后端 %s 失败，准备回退", provider.name,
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
            logger.warning(
                "所有文档解析后端均失败", extra={"code": "understanding_all_failed"}
            )
            raise DomainError("所有文档解析后端均失败，请检查配置或稍后重试")
        finally:
            self._storage.discard(document)
