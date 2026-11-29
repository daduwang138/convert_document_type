"""上传限额的应用层守卫：单文件/批量总量限制，落盘前拦截。

HTTP 入口用配置级策略调用同一实现；store_uploads 自带基线策略兜底，
保证未来任何新入口直接调用用例时不会绕过限额。
"""

from __future__ import annotations

import io

import pytest

from convert_tool.application.dto import SourceContent
from convert_tool.application.upload import (
    UploadPolicy,
    enforce_upload_limits,
    store_uploads,
)
from convert_tool.domain.exceptions import UploadLimitError
from convert_tool.domain.value_objects import Document, FileFormat

MB = 1024 * 1024


def _source(name: str, size: int) -> SourceContent:
    return SourceContent(name=name, stream=io.BytesIO(b"x" * min(size, 16)), size=size)


class RecordingStore:
    """只记录落盘调用的窄存储桩。"""

    def __init__(self) -> None:
        self.stored: list[str] = []

    def store_upload(self, name: str, content) -> Document:
        data = content.read()
        self.stored.append(name)
        return Document(f"id-{name}", name, FileFormat.from_filename(name), len(data))

    def discard(self, document: Document) -> None:
        pass

    def read_bytes(self, document: Document) -> bytes:
        return b""

    def exists(self, document: Document) -> bool:
        return True


def test_single_file_over_limit_is_rejected():
    with pytest.raises(UploadLimitError) as raised:
        enforce_upload_limits(UploadPolicy(1, 10), [_source("a.pdf", 2 * MB)])
    assert raised.value.status_code == 413
    assert "a.pdf" in raised.value.message
    assert "超过" in raised.value.message


def test_batch_total_over_limit_is_rejected():
    sources = [_source("a.pdf", 600 * 1024), _source("b.pdf", 600 * 1024)]
    with pytest.raises(UploadLimitError) as raised:
        enforce_upload_limits(UploadPolicy(10, 1), sources)
    assert raised.value.status_code == 413
    assert "上传总量" in raised.value.message


def test_unknown_size_skips_single_check():
    enforce_upload_limits(UploadPolicy(1, 10), [_source("a.pdf", 0)])


def test_within_limits_passes():
    enforce_upload_limits(UploadPolicy(1, 10), [_source("a.pdf", 512 * 1024)])


def test_store_uploads_rejects_before_touching_storage():
    store = RecordingStore()
    with pytest.raises(UploadLimitError):
        store_uploads(store, [_source("big.pdf", 200 * MB)])
    assert store.stored == []


def test_store_uploads_honors_explicit_policy():
    store = RecordingStore()
    with pytest.raises(UploadLimitError):
        store_uploads(store, [_source("a.pdf", 4)], policy=UploadPolicy(0, 0))
    assert store.stored == []


def test_store_uploads_baseline_allows_normal_file():
    store = RecordingStore()
    documents = store_uploads(store, [_source("a.pdf", 16)])
    assert store.stored == ["a.pdf"]
    assert len(documents) == 1
