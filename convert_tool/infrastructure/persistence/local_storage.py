from __future__ import annotations

import shutil
import time
import uuid
from dataclasses import replace
from pathlib import Path
from typing import BinaryIO

from convert_tool.domain.exceptions import StorageError
from convert_tool.domain.ports import FileValidator
from convert_tool.domain.value_objects import BlobRef, Document, FileFormat

from ..validation import MagicNumberValidator


class LocalFileStorage:
    def __init__(self, root: Path, validator: FileValidator | None = None) -> None:
        self._blobs = root / "blobs"
        self._blobs.mkdir(parents=True, exist_ok=True)
        self._validator = validator or MagicNumberValidator()

    def ref_of(self, document: Document) -> BlobRef:
        return BlobRef(f"{document.file_id}{document.format.extension}")

    def path_of_ref(self, ref: BlobRef) -> Path:
        return self._blobs / ref.token

    def path_of(self, document: Document) -> Path:
        return self.path_of_ref(self.ref_of(document))

    def store_upload(self, name: str, content: BinaryIO) -> Document:
        self._validator.validate(name, content)
        file_format = FileFormat.from_filename(name)
        file_id = uuid.uuid4().hex
        safe_name = name.replace("\\", "/").rsplit("/", 1)[-1]
        document = Document(file_id=file_id, name=safe_name, format=file_format, size=0)
        path = self.path_of(document)
        try:
            content.seek(0)
            with path.open("wb") as destination:
                shutil.copyfileobj(content, destination)
            return replace(document, size=path.stat().st_size)
        except OSError as error:
            # 中途失败会留下部分写入的文件，且上层补偿只回收已返回的文档。
            path.unlink(missing_ok=True)
            raise StorageError(f"保存上传文件失败: {error}") from error

    def allocate_result(self, task_id: str, target: FileFormat) -> BlobRef:
        return BlobRef(f"{task_id}{target.extension}")

    def publish_result(self, task_id: str, source_name: str, target: FileFormat) -> Document:
        ref = self.allocate_result(task_id, target)
        self.validate_result(ref)
        stem = Path(source_name).stem
        return Document(
            file_id=task_id,
            name=f"{stem}{target.extension}",
            format=target,
            size=self.path_of_ref(ref).stat().st_size,
        )

    def discard(self, document: Document) -> None:
        self.path_of(document).unlink(missing_ok=True)

    def validate_result(self, ref: BlobRef) -> None:
        path = self.path_of_ref(ref)
        if not path.exists() or path.stat().st_size == 0:
            raise StorageError("转换器未生成有效结果文件")

    def release_result(self, ref: BlobRef) -> None:
        self.path_of_ref(ref).unlink(missing_ok=True)

    def exists(self, document: Document) -> bool:
        return self.path_of(document).is_file()

    def read_bytes(self, document: Document) -> bytes:
        try:
            return self.path_of(document).read_bytes()
        except OSError as error:
            raise StorageError(f"读取文件失败: {error}") from error

    def purge_stale(self, max_age_seconds: float, protected_ids: set[str] | None = None) -> int:
        cutoff = time.time() - max_age_seconds
        protected = protected_ids or set()
        removed = 0
        for path in self._blobs.glob("*"):
            if not path.is_file() or path.stem in protected:
                continue
            try:
                if path.stat().st_mtime < cutoff:
                    path.unlink()
                    removed += 1
            except OSError:
                continue
        return removed
