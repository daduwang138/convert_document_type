from __future__ import annotations

import shutil
import tempfile
import zipfile
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import BinaryIO

from convert_tool.domain.ports import UploadStore
from convert_tool.domain.value_objects import Document

_COPY_CHUNK = 1024 * 1024


class ZipArchiveWriter:
    """把结果文档打包成 zip。

    提供 `path_for` 时按文件流式写入（内存只占压缩块），否则回退到
    `read_bytes` 的全量读取路径（供仅实现 UploadStore 端口的内存存储使用）。
    """

    def __init__(
        self,
        storage: UploadStore,
        path_for: Callable[[Document], Path] | None = None,
    ) -> None:
        self._storage = storage
        self._path_for = path_for

    def _write_entry(self, archive: zipfile.ZipFile, name: str, document: Document) -> None:
        if self._path_for is None:
            archive.writestr(name, self._storage.read_bytes(document))
            return
        with self._path_for(document).open("rb") as source, archive.open(name, "w") as target:
            shutil.copyfileobj(source, target, _COPY_CHUNK)

    def write(self, documents: Sequence[Document]) -> tuple[BinaryIO, str]:
        buffer = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024, mode="w+b")
        try:
            used_names: set[str] = set()
            with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                for document in documents:
                    base = document.name
                    stem, suffix = Path(base).stem, Path(base).suffix
                    candidate = base
                    counter = 1
                    while candidate in used_names:
                        candidate = f"{stem}({counter}){suffix}"
                        counter += 1
                    used_names.add(candidate)
                    self._write_entry(archive, candidate, document)
            buffer.seek(0)
            return buffer, "converted_files.zip"  # type: ignore[return-value]
        except Exception:
            buffer.close()
            raise
