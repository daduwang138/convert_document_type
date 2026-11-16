from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from convert_tool.domain.exceptions import StorageError
from convert_tool.domain.ports import UploadStore
from convert_tool.domain.value_objects import Document

from .dto import SourceContent


@dataclass(frozen=True)
class UploadPolicy:
    max_upload_mb: int = 100
    max_batch_mb: int = 500

    @property
    def single_limit_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def batch_limit_bytes(self) -> int:
        return self.max_batch_mb * 1024 * 1024


def store_uploads(storage: UploadStore, sources: Sequence[SourceContent]) -> list[Document]:
    stored: list[Document] = []
    try:
        for item in sources:
            document = storage.store_upload(item.name, item.stream)
            if item.size and document.size != item.size:
                raise StorageError(f"文件 {item.name} 落盘大小与上传大小不一致")
            stored.append(document)
        return stored
    except Exception:
        for document in stored:
            storage.discard(document)
        raise
