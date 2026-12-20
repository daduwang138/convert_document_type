"""上传限额透传：配置调大后不应被用例里的兜底默认值（100 MB）压回。"""

from __future__ import annotations

import io
import uuid
from pathlib import Path

import pytest

from convert_tool.application.dto import SourceContent
from convert_tool.application.upload import UploadPolicy
from convert_tool.application.use_cases.conversion import CreateConversionBatchUseCase
from convert_tool.config.settings import Settings
from convert_tool.domain.exceptions import UploadLimitError
from convert_tool.domain.services import ConversionPolicy
from convert_tool.domain.value_objects import Document, FileFormat
from convert_tool.interfaces.http.app import body_limit_bytes, declared_body_too_large

from .conftest import FakeCatalog, capability
from .fixtures.in_memory_task_repository import InMemoryTaskRepository

BIG = 150 * 1024 * 1024  # 150 MB：超过默认 100 MB 上限，但低于配置的 300 MB


class BigFileStorage:
    """声明式大文件存储：按源文件声明的大小登记，不真的读 150 MB 内容。"""

    def __init__(self) -> None:
        self.discarded: list[str] = []

    def store_upload(self, name: str, content) -> Document:  # noqa: ANN001
        return Document(uuid.uuid4().hex, name, FileFormat.from_filename(name), BIG)

    def discard(self, document: Document) -> None:
        self.discarded.append(document.file_id)


def _use_case(storage, clock, ids, upload_policy: UploadPolicy | None) -> object:
    return CreateConversionBatchUseCase(
        ConversionPolicy(FakeCatalog([capability("docx", "pdf")])),
        storage,
        InMemoryTaskRepository(),
        clock,
        ids,
        upload_policy=upload_policy,
    )


def _sources() -> list[SourceContent]:
    return [SourceContent(name="大文件.docx", stream=io.BytesIO(b"x"), size=BIG)]


def test_configured_policy_allows_file_above_default_limit(clock, ids) -> None:
    use_case = _use_case(BigFileStorage(), clock, ids, UploadPolicy(300, 500))

    task_ids = use_case.execute(_sources(), FileFormat("pdf"))

    assert len(task_ids) == 1


def test_missing_policy_keeps_baseline_limit(clock, ids) -> None:
    use_case = _use_case(BigFileStorage(), clock, ids, None)

    with pytest.raises(UploadLimitError):
        use_case.execute(_sources(), FileFormat("pdf"))


def _declared(method: str, path: str, content_length: str | None):
    from types import SimpleNamespace

    headers = {} if content_length is None else {"content-length": content_length}
    return SimpleNamespace(method=method, url=SimpleNamespace(path=path), headers=headers)


def test_oversized_declared_body_is_rejected_before_reading():
    settings = Settings(Path("s"), Path("w"), max_batch_mb=1)
    limit = body_limit_bytes(settings)
    assert limit > 1024 * 1024  # 为 multipart 边界与字段头留出余量

    assert (
        declared_body_too_large(_declared("POST", "/api/conversions", str(limit)), settings)
        is False
    )
    assert (
        declared_body_too_large(_declared("POST", "/api/conversions", str(limit + 1)), settings)
        is True
    )


def test_undeclared_or_unrelated_bodies_are_left_to_later_checks():
    settings = Settings(Path("s"), Path("w"), max_batch_mb=1)

    # 分块传输没有 Content-Length；非上传路径与 GET 不受限。
    assert declared_body_too_large(_declared("POST", "/api/conversions", None), settings) is False
    assert (
        declared_body_too_large(_declared("POST", "/api/tasks/archive", "chunked"), settings)
        is False
    )
    assert declared_body_too_large(_declared("GET", "/api/tasks", str(10**12)), settings) is False
