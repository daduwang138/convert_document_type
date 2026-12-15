"""HTML / 纯文本 → PDF 的纯 Python 兜底（无 LibreOffice 时）。"""

from __future__ import annotations

import pymupdf

from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.markdown_pdf import (
    HtmlToPdfConverter,
    TextToPdfConverter,
)


class _NoRunner:
    available = False


def _text(path):
    document = pymupdf.open(str(path))
    try:
        return "".join(page.get_text("text") for page in document)
    finally:
        document.close()


def test_html_to_pdf_fallback_without_libreoffice(tmp_path):
    source = tmp_path / "page.html"
    source.write_text("<h1>Title</h1><p>Hello HTML 2026</p>", encoding="utf-8")
    target = tmp_path / "out.pdf"

    HtmlToPdfConverter(_NoRunner()).convert(
        ConversionContext(ConversionKey(FileFormat("html"), FileFormat("pdf")), source, target)
    )

    text = _text(target)
    assert "Title" in text
    assert "Hello HTML 2026" in text


def test_text_to_pdf_fallback_without_libreoffice(tmp_path):
    source = tmp_path / "note.txt"
    source.write_text("Plain line one\nLine two 2026", encoding="utf-8")
    target = tmp_path / "out.pdf"

    TextToPdfConverter(_NoRunner()).convert(
        ConversionContext(ConversionKey(FileFormat("txt"), FileFormat("pdf")), source, target)
    )

    text = _text(target)
    assert "Plain line one" in text
    assert "Line two 2026" in text


def test_html_to_pdf_capability_available_without_libreoffice():
    from convert_tool.infrastructure.converters.factory import build_converter_registry

    registry = build_converter_registry(libreoffice_path=None)
    for source in ("html", "txt"):
        capability = registry.find(ConversionKey(FileFormat(source), FileFormat("pdf")))
        assert capability is not None
        assert capability.available is True


def test_html_to_pdf_sanitizes_external_css_and_scripts(tmp_path):
    """带外部 <link>/<script> 的整站页面：原样喂 Story 会中途失败只排出前几段。"""
    paragraphs = "".join(
        f"<p>正文段落 {index:03d} 用于验证整篇都能排进 PDF。</p>" for index in range(1, 81)
    )
    source = tmp_path / "gov.html"
    source.write_text(
        "<!doctype html><html><head><meta charset='utf-8'><title>标题</title>"
        "<link rel='stylesheet' href='../../../images/missing_style.css'>"
        "<style>p{color:#333}</style><script>var appendix='<a href=\"x.docx\">附件</a>';</script>"
        f"</head><body>{paragraphs}<p>最后一段结尾 2026</p></body></html>",
        encoding="utf-8",
    )
    target = tmp_path / "gov.pdf"

    HtmlToPdfConverter(_NoRunner()).convert(
        ConversionContext(ConversionKey(FileFormat("html"), FileFormat("pdf")), source, target)
    )

    text = _text(target)
    assert "正文段落 001" in text
    assert "正文段落 080" in text
    assert "最后一段结尾 2026" in text


def test_html_to_text_skips_display_none_and_hidden_blocks():
    from convert_tool.infrastructure.converters.markup import html_to_text

    text = html_to_text(
        "<html><body><p>可见正文</p>"
        "<ol style='padding-left:20px; display: none;'><li>隐藏的重复附件列表</li></ol>"
        "<div hidden>隐藏属性内容</div>"
        "<p>结尾</p></body></html>"
    )

    assert "可见正文" in text
    assert "结尾" in text
    assert "隐藏的重复附件列表" not in text
    assert "隐藏属性内容" not in text
