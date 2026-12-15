from __future__ import annotations

import re
from html import escape
from html.parser import HTMLParser
from typing import Any
from urllib.parse import urlparse

from convert_tool.domain.exceptions import ConversionError

from .contracts import ConversionContext

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_BULLET = re.compile(r"^\s*[-*+]\s+(.*)$")
_ORDERED = re.compile(r"^\s*\d+[.)]\s+(.*)$")
_RULE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
_SAFE_LINK_SCHEMES = frozenset({"http", "https", "mailto"})


def _render_link(match: Any) -> str:
    label, target = match.group(1), match.group(2).strip()
    scheme = urlparse(target).scheme.lower()
    if scheme and scheme not in _SAFE_LINK_SCHEMES:
        return label
    return f'<a href="{target}">{label}</a>'


def _inline(text: str) -> str:
    rendered = escape(text)
    rendered = re.sub(r"`([^`]+)`", r"<code>\1</code>", rendered)
    rendered = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", rendered)
    rendered = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", rendered)
    rendered = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", _render_link, rendered)
    return rendered


def markdown_to_html(source: str) -> str:
    """零依赖的常用 Markdown 子集渲染：标题、列表、代码块、引用、水平线与行内样式。"""
    out: list[str] = []
    paragraph: list[str] = []
    list_tag: str | None = None
    code: list[str] | None = None

    def flush_paragraph() -> None:
        if paragraph:
            out.append(f"<p>{_inline(' '.join(paragraph))}</p>")
            paragraph.clear()

    def close_list() -> None:
        nonlocal list_tag
        if list_tag:
            out.append(f"</{list_tag}>")
            list_tag = None

    for line in source.splitlines():
        if line.strip().startswith("```"):
            if code is None:
                flush_paragraph()
                close_list()
                code = []
            else:
                out.append(f"<pre><code>{escape(chr(10).join(code))}</code></pre>")
                code = None
            continue
        if code is not None:
            code.append(line)
            continue
        if not line.strip():
            flush_paragraph()
            close_list()
            continue
        if _RULE.match(line):
            flush_paragraph()
            close_list()
            out.append("<hr>")
            continue
        heading = _HEADING.match(line)
        if heading:
            flush_paragraph()
            close_list()
            level = len(heading.group(1))
            out.append(f"<h{level}>{_inline(heading.group(2))}</h{level}>")
            continue
        item = _BULLET.match(line) or _ORDERED.match(line)
        if item:
            flush_paragraph()
            wanted = "ol" if _ORDERED.match(line) else "ul"
            if list_tag != wanted:
                close_list()
                out.append(f"<{wanted}>")
                list_tag = wanted
            out.append(f"<li>{_inline(item.group(1))}</li>")
            continue
        close_list()
        if line.startswith("> "):
            flush_paragraph()
            out.append(f"<blockquote>{_inline(line[2:])}</blockquote>")
            continue
        paragraph.append(line.strip())
    flush_paragraph()
    close_list()
    if code is not None:
        out.append(f"<pre><code>{escape(chr(10).join(code))}</code></pre>")
    return (
        '<!doctype html>\n<html><head><meta charset="utf-8"></head><body>\n'
        + "\n".join(out)
        + "\n</body></html>\n"
    )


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
