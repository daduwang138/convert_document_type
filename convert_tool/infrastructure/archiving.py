from __future__ import annotations

import tempfile
import zipfile
from collections.abc import Sequence
from pathlib import Path
from typing import BinaryIO

from convert_tool.domain.ports import UploadStore
from convert_tool.domain.value_objects import Document


class ZipArchiveWriter:
    def __init__(self, storage: UploadStore) -> None:
        self._storage = storage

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
                    archive.writestr(candidate, self._storage.read_bytes(document))
            buffer.seek(0)
            return buffer, "converted_files.zip"  # type: ignore[return-value]
        except Exception:
            buffer.close()
            raise
