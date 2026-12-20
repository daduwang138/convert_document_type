"""Zip archive limits (zip bomb guard): entry count and total decompressed size."""

from __future__ import annotations

import zipfile

import pytest

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters import input_guard
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.factory import build_converter_registry
from convert_tool.infrastructure.converters.input_guard import (
    SourceCheckedConverter,
    check_archive_limits,
    load_docx_document,
)


def _bomb(path, entry_name="payload.bin", size_mb=20):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(entry_name, b"\0" * (size_mb * 1024 * 1024))


def _run(fmt_from, fmt_to, source, target):
    key = ConversionKey(FileFormat(fmt_from), FileFormat(fmt_to))
    build_converter_registry().resolve(key).convert(ConversionContext(key, source, target))


def test_small_archive_passes(tmp_path):
    path = tmp_path / "ok.zip"
    _bomb(path, entry_name="a.txt", size_mb=1)
    with zipfile.ZipFile(path) as archive:
        check_archive_limits(archive, path, "TEST")


def test_decompressed_size_limit_rejects_bomb(tmp_path):
    path = tmp_path / "bomb.zip"
    _bomb(path)
    with zipfile.ZipFile(path) as archive, pytest.raises(ConversionError, match="MB"):
        check_archive_limits(archive, path, "TEST")


def test_entry_count_limit_rejects_too_many_entries(tmp_path, monkeypatch):
    monkeypatch.setattr(input_guard, "MAX_ARCHIVE_ENTRIES", 2)
    path = tmp_path / "many.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("a.txt", "a")
        archive.writestr("b.txt", "b")
        archive.writestr("c.txt", "c")
    with zipfile.ZipFile(path) as archive, pytest.raises(ConversionError, match=r"3 .* 2"):
        check_archive_limits(archive, path, "TEST")


def test_ooxml_wrapper_rejects_zip_bomb(tmp_path):
    source = tmp_path / "bomb.docx"
    _bomb(source, entry_name="word/document.xml")

    class _Inner:
        called = False

        def convert(self, context):
            self.called = True
            return None

    inner = _Inner()
    wrapper = SourceCheckedConverter(inner)
    key = ConversionKey(FileFormat("docx"), FileFormat("txt"))
    with pytest.raises(ConversionError, match="MB"):
        wrapper.convert(ConversionContext(key, source, tmp_path / "out.txt"))
    assert inner.called is False


def test_docx_loader_rejects_zip_bomb(tmp_path):
    source = tmp_path / "bomb.docx"
    _bomb(source, entry_name="word/document.xml")
    with pytest.raises(ConversionError, match="MB"):
        load_docx_document(source)


def test_cbz_zip_bomb_is_rejected(tmp_path):
    source = tmp_path / "bomb.cbz"
    _bomb(source, entry_name="01.jpg")
    with pytest.raises(ConversionError, match="MB"):
        _run("cbz", "pdf", source, tmp_path / "out.pdf")


def test_epub_zip_bomb_is_rejected(tmp_path):
    source = tmp_path / "bomb.epub"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr(
            "META-INF/container.xml",
            '<container><rootfiles><rootfile full-path="OEBPS/content.opf"/></rootfiles></container>',
        )
    with zipfile.ZipFile(source, "a", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("OEBPS/chapter.xhtml", b"\0" * (20 * 1024 * 1024))
    with pytest.raises(ConversionError, match="MB"):
        _run("epub", "txt", source, tmp_path / "out.txt")
