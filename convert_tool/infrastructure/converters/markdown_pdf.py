"""Markdown → PDF：复用零依赖 Markdown→HTML 子集，用 PyMuPDF Story 排版。

排版能力上限与 `md → html` 一致（标题、列表、引用、代码块、行内样式），
表格尚未解析——所以能力标签是「尽力还原」而非像素级还原。
"""

from __future__ import annotations

import re

from .contracts import ConversionContext

# MuPDF Story 不认外部样式表与脚本：原样喂带 <link>/<script> 的政府网页会中途
# 排版失败只产出前 1/3 文字（实测 577/1740 字）。排版前把这类非正文节点整体去掉。
_NON_RENDERED = re.compile(r"(?is)<(script|style|noscript)\b[^>]*>.*?</\1\s*>")
_COMMENT = re.compile(r"(?s)<!--.*?-->")
_LINK_TAG = re.compile(r"(?is)<link\b[^>]*>")


def _sanitize_html(html: str) -> str:
    """去掉不渲染的 script/style/noscript、注释与 <link>，保证 Story 能排完整篇。"""
    cleaned = _COMMENT.sub("", html)
    cleaned = _NON_RENDERED.sub("", cleaned)
    return _LINK_TAG.sub("", cleaned)


PAGE_WIDTH = 595.28  # A4
PAGE_HEIGHT = 841.89
MARGIN = 56.7  # 2cm

_CSS = """
body { font-family: china-ss; font-size: 11pt; line-height: 1.6; margin: 0; }
h1 { font-size: 22pt; margin: 18pt 0 10pt; }
h2 { font-size: 18pt; margin: 16pt 0 8pt; }
h3 { font-size: 15pt; margin: 14pt 0 8pt; }
h4, h5, h6 { font-size: 12pt; margin: 12pt 0 6pt; }
p { margin: 6pt 0; }
ul, ol { margin: 6pt 0 6pt 18pt; }
li { margin: 2pt 0; }
blockquote { margin: 8pt 0; padding-left: 10pt; color: #555; border-left: 2pt solid #999; }
pre { margin: 8pt 0; padding: 8pt; background-color: #f4f4f4; white-space: pre-wrap; }
code { font-family: china-ss; }
hr { border: none; border-top: 0.5pt solid #ccc; margin: 12pt 0; }
a { color: #0645ad; }
"""


def _render_html(context: ConversionContext, html: str) -> None:
    """用 PyMuPDF Story 把 HTML 子集排版成 PDF。"""
    import pymupdf

    context.abort_if_requested()
    story = pymupdf.Story(html=_sanitize_html(html), user_css=_CSS)
    mediabox = pymupdf.Rect(0, 0, PAGE_WIDTH, PAGE_HEIGHT)
    content = pymupdf.Rect(MARGIN, MARGIN, PAGE_WIDTH - MARGIN, PAGE_HEIGHT - MARGIN)

    def rectfn(*_):
        # Story 每次请求新矩形就是一页，页级边界正好用于检查取消。
        context.abort_if_requested()
        return (mediabox, content, pymupdf.Matrix(1, 1))

    document = story.write_with_links(rectfn)
    try:
        document.save(str(context.target_path), garbage=4, deflate=True)
    finally:
        document.close()


class MarkdownToPdfConverter:
    def convert(self, context: ConversionContext) -> None:
        from .markup import markdown_to_html

        source = context.source_path.read_text(encoding="utf-8", errors="replace")
        _render_html(context, markdown_to_html(source))


class HtmlToPdfConverter:
    """HTML → PDF：优先 LibreOffice，未安装时用 PyMuPDF Story 内置排版兜底。"""

    def __init__(self, runner) -> None:
        self._runner = runner

    def convert(self, context: ConversionContext) -> None:
        if getattr(self._runner, "available", False):
            self._runner.convert_to(
                source=context.source_path,
                target_path=context.target_path,
                target=context.key.target,
            )
            return
        source = context.source_path.read_text(encoding="utf-8", errors="replace")
        _render_html(context, source)


class TextToPdfConverter:
    """纯文本 → PDF：优先 LibreOffice，未安装时用 PyMuPDF Story 内置排版兜底。"""

    def __init__(self, runner) -> None:
        self._runner = runner

    def convert(self, context: ConversionContext) -> None:
        if getattr(self._runner, "available", False):
            self._runner.convert_to(
                source=context.source_path,
                target_path=context.target_path,
                target=context.key.target,
            )
            return
        from html import escape

        source = context.source_path.read_text(encoding="utf-8", errors="replace")
        paragraphs = "".join(f"<p>{escape(line)}</p>" for line in source.splitlines())
        _render_html(context, f"<!doctype html><html><body>{paragraphs}</body></html>")
