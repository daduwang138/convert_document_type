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


def test_epub_embeds_images_links_and_strips_active_content(tmp_path):
    from io import BytesIO

    from PIL import Image

    image_buffer = BytesIO()
    Image.new("RGB", (40, 30), (0, 180, 0)).save(image_buffer, format="PNG")
    source = tmp_path / "rich.epub"
    with zipfile.ZipFile(source, "w") as archive:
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
            "<html><body><h1>Rich Chapter</h1>"
            '<p>见 <a href="https://example.com/x">链接</a> 与 '
            '<a href="javascript:alert(1)">坏链接</a></p>'
            '<p><img src="images/pic.png" alt="示意图"/></p>'
            "<script>alert(1)</script></body></html>",
        )
        archive.writestr("OEBPS/images/pic.png", image_buffer.getvalue())

    html_out = tmp_path / "rich.html"
    _run("epub", "html", source, html_out)
    html = html_out.read_text(encoding="utf-8")
    assert 'src="data:image/png;base64,' in html
    assert 'href="https://example.com/x"' in html
    assert "javascript:" not in html
    assert "<script" not in html and "alert(1)" not in html

    md_out = tmp_path / "rich.md"
    _run("epub", "md", source, md_out)
    markdown = md_out.read_text(encoding="utf-8")
    assert "# Rich Chapter" in markdown
    assert "[链接](https://example.com/x)" in markdown
    assert "![示意图](data:image/png;base64," in markdown
    assert "javascript:" not in markdown
    assert "坏链接" in markdown
