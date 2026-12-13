"""分块路径的触发条件：30 页起自动切片并行，超大文档仍按 100 页切。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _make_pdf(path: Path, pages: int) -> None:
    pymupdf = pytest.importorskip("pymupdf")
    document = pymupdf.open()
    for index in range(pages):
        page = document.new_page()
        page.insert_text((72, 72), f"Page {index + 1} text", fontsize=12)
    document.save(str(path))
    document.close()


def _run_convert_delegation(tmp_path: Path, pages: int, monkeypatch) -> list[int | None]:
    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.pdf import PdfToDocxConverter

    pdf = tmp_path / f"doc_{pages}.pdf"
    _make_pdf(pdf, pages)
    converter = PdfToDocxConverter(scanned_fallback=None, max_pages=1500)
    calls: list[int | None] = []

    def fake_chunked(self, context, chunk_size=None) -> None:
        calls.append(chunk_size)

    monkeypatch.setattr(PdfToDocxConverter, "_convert_pdf2docx_chunked", fake_chunked)
    context = ConversionContext(
        key=ConversionKey(FileFormat("pdf"), FileFormat("docx")),
        source_path=pdf,
        target_path=tmp_path / "out.docx",
    )
    converter._convert_pdf2docx(context, None)
    return calls


def test_small_document_does_not_chunk(tmp_path, monkeypatch):
    from convert_tool.infrastructure.converters.docx_chunks import AUTO_CHUNK_THRESHOLD_PAGES

    pages = AUTO_CHUNK_THRESHOLD_PAGES - 1
    assert _run_convert_delegation(tmp_path, pages, monkeypatch) == []


def test_mid_size_document_chunks_with_auto_size(tmp_path, monkeypatch):
    from convert_tool.infrastructure.converters.docx_chunks import (
        AUTO_CHUNK_SIZE_PAGES,
        AUTO_CHUNK_THRESHOLD_PAGES,
    )

    calls = _run_convert_delegation(tmp_path, AUTO_CHUNK_THRESHOLD_PAGES, monkeypatch)
    assert calls == [AUTO_CHUNK_SIZE_PAGES]


def test_huge_document_keeps_large_chunks(tmp_path, monkeypatch):
    from convert_tool.infrastructure.converters.docx_chunks import (
        CHUNK_SIZE_PAGES,
        CHUNK_THRESHOLD_PAGES,
    )

    calls = _run_convert_delegation(tmp_path, CHUNK_THRESHOLD_PAGES + 1, monkeypatch)
    assert calls == [CHUNK_SIZE_PAGES]
