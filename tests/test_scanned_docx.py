"""扫描件 PDF → 可编辑 DOCX 的自动回退（设计节点见 docs/TEST_DESIGN.md）。"""

from __future__ import annotations

import zipfile

import pytest

from convert_tool.domain.value_objects import (
    ConversionKey,
    Document,
    FileFormat,
    OcrLine,
    OcrPage,
)
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.factory import build_converter_registry
from convert_tool.infrastructure.converters.scanned_pdf import OcrEditableDocxFallback
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage

KEY = ConversionKey(FileFormat("pdf"), FileFormat("docx"))


class StubOcr:
    def __init__(self, storage: LocalFileStorage) -> None:
        self._storage = storage
        self.calls = 0

    @property
    def status(self):
        from convert_tool.domain.value_objects import OcrStatus

        return OcrStatus("stub", True, "")

    def recognize(self, document: Document) -> tuple[OcrPage, ...]:
        self.calls += 1
        return (
            OcrPage(
                page=1,
                lines=("第一行", "第二行"),
                boxes=(
                    OcrLine("第一行", confidence=1.0),
                    OcrLine("第二行", confidence=1.0),
                ),
            ),
        )


def _make_pdf(path, text: str | None) -> None:
    import pymupdf

    document = pymupdf.open()
    page = document.new_page()
    if text:
        page.insert_text((72, 72), text)
    document.save(path)
    document.close()


def _read_docx_text(path) -> tuple[list[str], list[str]]:
    import re

    with zipfile.ZipFile(path) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
        texts = re.findall(r"<w:t[^>]*>([^<]*)</w:t>", xml)
        media = [name for name in archive.namelist() if name.startswith("word/media/")]
    return texts, media


def test_text_layer_pdf_uses_pdf2docx(tmp_path):
    pytest.importorskip("pdf2docx")
    pdf = tmp_path / "text.pdf"
    _make_pdf(pdf, "Hello editable PDF")
    out = tmp_path / "out.docx"

    build_converter_registry().resolve(KEY).convert(ConversionContext(KEY, pdf, out))

    texts, _ = _read_docx_text(out)
    assert any("Hello" in text for text in texts)


def test_scanned_pdf_falls_back_to_editable_ocr(tmp_path):
    storage = LocalFileStorage(tmp_path)
    ocr = StubOcr(storage)
    pdf = tmp_path / "scan.pdf"
    _make_pdf(pdf, None)
    out = tmp_path / "out.docx"

    registry = build_converter_registry(scanned_fallback=OcrEditableDocxFallback(ocr, storage))
    registry.resolve(KEY).convert(ConversionContext(KEY, pdf, out))

    assert ocr.calls == 1
    texts, media = _read_docx_text(out)
    assert texts == ["第一行", "第二行"]
    assert media == []  # 没有嵌入图片，纯可编辑文本


def test_scanned_pdf_without_fallback_reports_clear_error(tmp_path):
    pdf = tmp_path / "scan.pdf"
    _make_pdf(pdf, None)
    out = tmp_path / "out.docx"

    with pytest.raises(Exception, match="扫描件"):
        build_converter_registry().resolve(KEY).convert(ConversionContext(KEY, pdf, out))


def test_scanned_pdf_falls_back_to_markdown_and_text(tmp_path):
    """扫描件 → MD/TXT 走 OCR 回退（之前直接报错）。"""
    from convert_tool.infrastructure.converters.scanned_pdf import OcrTextFallback

    source = tmp_path / "scan.pdf"
    _make_pdf(source, None)
    storage = LocalFileStorage(tmp_path / "storage")
    for target, markdown in (("md", True), ("txt", False)):
        target_path = tmp_path / f"scan.{target}"
        key = ConversionKey(FileFormat("pdf"), FileFormat(target))
        fallback = OcrTextFallback(StubOcr(storage), storage, markdown=markdown)
        if target == "md":
            from convert_tool.infrastructure.converters.pdf_markdown import (
                PdfToMarkdownConverter,
            )

            PdfToMarkdownConverter(fallback).convert(ConversionContext(key, source, target_path))
        else:
            from convert_tool.infrastructure.converters.pdf import PdfToTextConverter

            PdfToTextConverter(fallback).convert(ConversionContext(key, source, target_path))
        content = target_path.read_text(encoding="utf-8")
        assert "第一行" in content and "第二行" in content
