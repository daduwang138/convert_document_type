"""P6 专业格式：EML / EPUB / CBZ 转换行为与边界。"""

from __future__ import annotations

import zipfile

import pymupdf
import pytest

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.factory import build_converter_registry


def _run(fmt_from, fmt_to, source, target):
    key = ConversionKey(FileFormat(fmt_from), FileFormat(fmt_to))
    build_converter_registry().resolve(key).convert(ConversionContext(key, source, target))


def _make_eml(path):
    path.write_text(
        "From: a@x.com\nTo: b@y.com\nSubject: Greetings 2026\n"
        "Content-Type: text/plain; charset=utf-8\n\nHello body line",
        encoding="utf-8",
    )


def _make_epub(path, drm=False):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(
            "META-INF/container.xml",
            '<container><rootfiles><rootfile full-path="OEBPS/content.opf"/></rootfiles></container>',
        )
        archive.writestr(
            "OEBPS/content.opf",
            '<package><manifest><item id="c1" href="c1.xhtml"/></manifest>'
            '<spine><itemref idref="c1"/></spine></package>',
        )
        archive.writestr(
            "OEBPS/c1.xhtml",
            "<html><body><h1>Chapter One</h1><p>Hello EPUB body</p></body></html>",
        )
        if drm:
            archive.writestr("META-INF/encryption.xml", "<encryption/>")


def test_eml_to_markdown_includes_subject_and_body(tmp_path):
    source = tmp_path / "mail.eml"
    _make_eml(source)
    target = tmp_path / "mail.md"
    _run("eml", "md", source, target)
    text = target.read_text(encoding="utf-8")
    assert "# Greetings 2026" in text
    assert "Hello body line" in text


def test_epub_to_markdown_keeps_heading(tmp_path):
    source = tmp_path / "book.epub"
    _make_epub(source)
    target = tmp_path / "book.md"
    _run("epub", "md", source, target)
    text = target.read_text(encoding="utf-8")
    assert "# Chapter One" in text
    assert "Hello EPUB body" in text


def test_epub_drm_is_rejected(tmp_path):
    source = tmp_path / "drm.epub"
    _make_epub(source, drm=True)
    with pytest.raises(ConversionError, match="DRM"):
        _run("epub", "txt", source, tmp_path / "out.txt")


def test_cbz_to_pdf_page_count(tmp_path):
    source = tmp_path / "comic.cbz"
    with zipfile.ZipFile(source, "w") as archive:
        for index in range(2):
            pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 30, 40))
            pix.set_rect(pix.irect, (100, 120, 140))
            archive.writestr(f"{index + 1}.png", pix.tobytes("png"))
    target = tmp_path / "comic.pdf"
    _run("cbz", "pdf", source, target)
    document = pymupdf.open(str(target))
    try:
        assert document.page_count == 2
    finally:
        document.close()
