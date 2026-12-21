from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import Any

from convert_tool.domain.exceptions import ConversionError

from .contracts import ConversionContext


def markdown_to_html(source: str) -> str:
    """Markdown → 语义 HTML：与 JSON/LaTeX 共用同一份 markdown_ast 解析结果。"""
    from .markdown_ast import parse_markdown, render_html

    return render_html(parse_markdown(source))


_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "source",
        "track",
        "wbr",
    }
)
_DISPLAY_NONE = re.compile(r"display\s*:\s*none", re.IGNORECASE)


def _is_hidden(tag: str, attrs: list[tuple[str, str | None]]) -> bool:
    """带 `hidden` 属性或内联 `display:none` 的节点不可见：政府网页常用它藏一份
    给脚本用的重复附件列表，抽正文时不能算进去（浏览器/排版引擎都不显示）。"""
    if tag in _VOID_TAGS:
        return False
    for name, value in attrs:
        if name == "hidden":
            return True
        if name == "style" and value and _DISPLAY_NONE.search(value):
            return True
    return False


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0
        self._hidden: list[str] = []

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        elif self._skip == 0 and _is_hidden(tag, attrs):
            self._hidden.append(tag)
            self._skip += 1
        if tag in ("p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6"):
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        elif self._hidden and tag == self._hidden[-1]:
            self._hidden.pop()
            self._skip -= 1
        if tag in ("p", "div", "li", "tr", "blockquote"):
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.parts.append(data)

    def text(self) -> str:
        joined = "".join(self.parts)
        lines = [line.strip() for line in joined.splitlines()]
        return "\n".join(line for line in lines if line) + "\n"


def html_to_text(source: str) -> str:
    parser = _TextExtractor()
    parser.feed(source)
    return parser.text()


class MarkdownToHtmlConverter:
    def convert(self, context: ConversionContext) -> None:
        source = context.source_path.read_text(encoding="utf-8", errors="replace")
        context.abort_if_requested()
        context.target_path.write_text(markdown_to_html(source), encoding="utf-8")


class HtmlToTextConverter:
    def convert(self, context: ConversionContext) -> None:
        source = context.source_path.read_text(encoding="utf-8", errors="replace")
        context.abort_if_requested()
        context.target_path.write_text(html_to_text(source), encoding="utf-8")


class MarkdownToTextConverter:
    def convert(self, context: ConversionContext) -> None:
        source = context.source_path.read_text(encoding="utf-8", errors="replace")
        context.abort_if_requested()
        text = html_to_text(markdown_to_html(source))
        if not text.strip():
            raise ConversionError("Markdown 中没有可提取的文本")
        context.target_path.write_text(text, encoding="utf-8")
