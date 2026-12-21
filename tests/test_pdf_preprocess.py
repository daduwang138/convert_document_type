"""PDF 加密预处理：大文件走 mmap，不把整份 PDF 读进内存。"""

from __future__ import annotations

import io
from pathlib import Path

import pytest

from convert_tool.application.dto import SourceContent
from convert_tool.domain.exceptions import (
    EncryptedPdfOperationError,
    PdfPasswordInvalidError,
    PdfPasswordRequiredError,
)
from convert_tool.interfaces.http.routers import (
    _PDF_INLINE_READ_BYTES,
    _prepare_pdf_sources,
    _reject_encrypted_pdf_sources,
)

BIG_SIZE = _PDF_INLINE_READ_BYTES + 1


def _write_pdf(path: Path, *, password: str | None = None) -> None:
    pymupdf = pytest.importorskip("pymupdf")
    document = pymupdf.open()
    document.new_page().insert_text((72, 72), "secret content")
    if password:
        data = document.tobytes(
            encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw=password, owner_pw="owner"
        )
    else:
        data = document.tobytes()
    document.close()
    path.write_bytes(data)


class _MmapOnlyStream:
    """有 fileno 的真实文件流；任何 read() 调用都说明实现退回了整份读入内存。"""

    def __init__(self, handle) -> None:
        self._handle = handle
        self.read_called = False

    def fileno(self) -> int:
        return self._handle.fileno()

    def seek(self, *args) -> int:
        return self._handle.seek(*args)

    def tell(self) -> int:
        return self._handle.tell()

    def read(self, *args):
        self.read_called = True
        raise AssertionError("大 PDF 不应整份读入内存")


def _open_proxy(path: Path):
    handle = path.open("rb")
    return handle, _MmapOnlyStream(handle)


def test_large_plain_pdf_preprocess_uses_mmap_without_reading(tmp_path):
    pdf = tmp_path / "plain.pdf"
    _write_pdf(pdf)
    handle, proxy = _open_proxy(pdf)
    try:
        source = SourceContent(name="plain.pdf", stream=proxy, size=BIG_SIZE)
        prepared = _prepare_pdf_sources([source])
        assert prepared == [source]
        assert proxy.read_called is False
        assert proxy.tell() == 0
    finally:
        handle.close()


def test_large_encrypted_pdf_requires_password_without_full_read(tmp_path):
    pdf = tmp_path / "locked.pdf"
    _write_pdf(pdf, password="u1")
    handle, proxy = _open_proxy(pdf)
    try:
        source = SourceContent(name="locked.pdf", stream=proxy, size=BIG_SIZE)
        with pytest.raises(PdfPasswordRequiredError):
            _prepare_pdf_sources([source])
        assert proxy.read_called is False
    finally:
        handle.close()


def test_large_encrypted_pdf_rejects_wrong_password(tmp_path):
    pdf = tmp_path / "locked.pdf"
    _write_pdf(pdf, password="u1")
    handle, proxy = _open_proxy(pdf)
    try:
        source = SourceContent(name="locked.pdf", stream=proxy, size=BIG_SIZE)
        with pytest.raises(PdfPasswordInvalidError):
            _prepare_pdf_sources([source], "bad")
        assert proxy.read_called is False
    finally:
        handle.close()


def test_large_encrypted_pdf_decrypts_with_mmap(tmp_path):
    pdf = tmp_path / "locked.pdf"
    _write_pdf(pdf, password="u1")
    handle, proxy = _open_proxy(pdf)
    try:
        source = SourceContent(name="locked.pdf", stream=proxy, size=BIG_SIZE)
        prepared = _prepare_pdf_sources([source], "u1")
        assert proxy.read_called is False
        assert len(prepared) == 1
        assert isinstance(prepared[0].stream, io.BytesIO)
        assert prepared[0].size > 0
        pymupdf = pytest.importorskip("pymupdf")
        opened = pymupdf.open(stream=prepared[0].stream.getvalue(), filetype="pdf")
        try:
            assert not opened.needs_pass
            assert opened.page_count == 1
        finally:
            opened.close()
    finally:
        handle.close()


def test_large_plain_pdf_operation_check_uses_mmap(tmp_path):
    pdf = tmp_path / "plain.pdf"
    _write_pdf(pdf)
    handle, proxy = _open_proxy(pdf)
    try:
        source = SourceContent(name="plain.pdf", stream=proxy, size=BIG_SIZE)
        _reject_encrypted_pdf_sources([source])
        assert proxy.read_called is False
        assert proxy.tell() == 0
    finally:
        handle.close()


def test_large_encrypted_pdf_operation_check_rejects_with_mmap(tmp_path):
    pdf = tmp_path / "locked.pdf"
    _write_pdf(pdf, password="u1")
    handle, proxy = _open_proxy(pdf)
    try:
        source = SourceContent(name="locked.pdf", stream=proxy, size=BIG_SIZE)
        with pytest.raises(EncryptedPdfOperationError):
            _reject_encrypted_pdf_sources([source])
        assert proxy.read_called is False
    finally:
        handle.close()


def test_small_pdf_still_works_from_bytes_stream(tmp_path):
    pdf = tmp_path / "small.pdf"
    _write_pdf(pdf)
    data = pdf.read_bytes()
    source = SourceContent(name="small.pdf", stream=io.BytesIO(data), size=len(data))
    assert _prepare_pdf_sources([source]) == [source]
    assert source.stream.tell() == 0
