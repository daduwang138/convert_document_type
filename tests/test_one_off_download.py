"""同步接口的一次性结果下载：无论正常结束还是客户端断开，结果文件都要释放。"""

from __future__ import annotations

import asyncio
import io
from pathlib import Path

import pytest

from convert_tool.application.dto import SourceContent
from convert_tool.application.use_cases.ocr import RunOcrUseCase
from convert_tool.application.use_cases.operations import RunDocumentOperationUseCase
from convert_tool.domain.exceptions import StorageError
from convert_tool.domain.value_objects import (
    FileFormat,
    OcrStatus,
    OperationCapability,
    OperationType,
)
from convert_tool.interfaces.http.routers import _ReleasingFileResponse
from tests.conftest import FakeStorage

SCOPE = {
    "type": "http",
    "method": "GET",
    "path": "/api/tasks/t1/result",
    "headers": [(b"host", b"127.0.0.1")],
    "asgi": {"spec_version": "2.4"},
}


class AlwaysSend:
    async def __call__(self, message):
        return None


class DisconnectOnBody:
    async def __call__(self, message):
        if message["type"] == "http.response.body":
            raise ConnectionError("client disconnected")


def test_result_is_released_after_completed_download(tmp_path):
    path = tmp_path / "out.pdf"
    path.write_bytes(b"%PDF-1.4 result")
    released: list[Path] = []
    response = _ReleasingFileResponse(path, release=lambda: released.append(path), filename="o.pdf")

    asyncio.run(response(SCOPE, None, AlwaysSend()))

    assert released == [path]


def test_result_is_released_when_client_disconnects(tmp_path):
    path = tmp_path / "out.pdf"
    path.write_bytes(b"%PDF-1.4 result")
    released: list[Path] = []
    response = _ReleasingFileResponse(path, release=lambda: released.append(path), filename="o.pdf")

    with pytest.raises(ConnectionError):
        asyncio.run(response(SCOPE, None, DisconnectOnBody()))

    assert released == [path]


def test_release_failure_does_not_mask_response_error(tmp_path):
    path = tmp_path / "out.pdf"
    path.write_bytes(b"%PDF-1.4 result")

    def failing_release():
        raise PermissionError("file is locked")

    response = _ReleasingFileResponse(path, release=failing_release, filename="o.pdf")

    # 响应本身的错误（这里是客户端断开）必须原样抛出，清理失败只记日志。
    with pytest.raises(ConnectionError):
        asyncio.run(response(SCOPE, None, DisconnectOnBody()))


class FailingAllocationStorage(FakeStorage):
    def allocate_result(self, task_id: str, target: FileFormat):
        raise StorageError("disk full")


def pdf_source() -> SourceContent:
    data = b"%PDF-1.4 sample"
    return SourceContent("a.pdf", io.BytesIO(data), len(data))


class StubEngine:
    @property
    def status(self) -> OcrStatus:
        return OcrStatus("stub", True)


def test_ocr_uploads_are_discarded_when_result_allocation_fails():
    storage = FailingAllocationStorage()
    use_case = RunOcrUseCase(storage, StubEngine(), writer=None, analyzer=None)

    with pytest.raises(StorageError, match="disk full"):
        use_case.execute([pdf_source()], FileFormat("pdf"))

    assert storage.blobs == {}
    assert len(storage.discarded) == 1


class SinglePdfCatalog:
    def require(self, operation):
        return OperationCapability(
            operation=OperationType.MERGE_DOCUMENTS,
            label="合并",
            result_name="merged.pdf",
            result_format=FileFormat("pdf"),
            min_files=1,
            max_files=None,
            available=True,
            accepted_formats=("pdf",),
        )


def test_operation_uploads_are_discarded_when_result_allocation_fails():
    storage = FailingAllocationStorage()
    use_case = RunDocumentOperationUseCase(SinglePdfCatalog(), runner=None, storage=storage)

    with pytest.raises(StorageError, match="disk full"):
        use_case.execute(OperationType.MERGE_DOCUMENTS, [pdf_source()])

    assert storage.blobs == {}
    assert len(storage.discarded) == 1
