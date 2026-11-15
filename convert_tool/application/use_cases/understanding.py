from __future__ import annotations

from typing import Sequence

from convert_tool.domain.exceptions import (
    DomainError,
    InvalidOperationInputError,
)
from convert_tool.domain.ports import DocumentUnderstandingProvider, UploadStore
from convert_tool.domain.value_objects import FileFormat

from ..dto import DocumentUnderstandingSnapshot, SourceContent
from ..upload import store_uploads


class ParseDocumentUseCase:
    """从可插拔的解析后端中选第一个可用的，统一处理上传与资源回收。"""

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
        provider = next((item for item in self._providers if item.available), None)
        if provider is None:
            raise DomainError("当前没有可用的文档解析后端")

        documents = store_uploads(self._storage, sources)
        document = documents[0]
        try:
            return DocumentUnderstandingSnapshot.from_result(provider.parse(document))
        finally:
            self._storage.discard(document)
