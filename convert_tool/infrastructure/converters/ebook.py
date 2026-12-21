"""电子书（.epub）→ 文本 / Markdown / HTML：zipfile + ElementTree，零依赖。

EPUB 是「zip 容器 + OPF 清单 + XHTML 章节」。这里按 spine 顺序读取章节正文，
本地内嵌图片以 data URI 嵌入 HTML/Markdown 输出；带 DRM 的 EPUB 直接拒绝（法律风险）。
"""

from __future__ import annotations

import base64
import mimetypes
import posixpath
import re
import zipfile
from html.parser import HTMLParser
from urllib.parse import unquote
from xml.etree import ElementTree

from convert_tool.domain.exceptions import ConversionError

from .contracts import ConversionContext
from .input_guard import check_archive_limits

_CONTAINER = "META-INF/container.xml"
_DRM = "META-INF/encryption.xml"
_BODY = re.compile(r"<body[^>]*>(.*)</body>", re.IGNORECASE | re.DOTALL)
_IMG_SRC = re.compile(r'(<img\b[^>]*?\bsrc\s*=\s*)(["\'])(.*?)\2', re.IGNORECASE | re.DOTALL)
_SCRIPT_BLOCK = re.compile(r"(?is)<script\b[^>]*>.*?</script\s*>")
_EVENT_HANDLER = re.compile(r"""(?is)\s+on[a-z]+\s*=\s*("[^"]*"|'[^']*'|[^\s>]+)""")
_UNSAFE_URI_ATTR = re.compile(
    r"""(?is)\b(href|src)\s*=\s*(["'])\s*(?:javascript|vbscript):[^"']*\2"""
)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _rootfile(archive: zipfile.ZipFile) -> str:
    root = ElementTree.fromstring(archive.read(_CONTAINER))
    for element in root.iter():
        if _local(element.tag) == "rootfile":
            return element.attrib.get("full-path", "")
    raise ConversionError("EPUB 缺少 container.xml 的 rootfile 声明")


def _spine_documents(archive: zipfile.ZipFile) -> list[str]:
    opf_path = _rootfile(archive)
    if not opf_path:
        raise ConversionError("EPUB 的 OPF 路径为空")
    opf = ElementTree.fromstring(archive.read(opf_path))
    manifest: dict[str, str] = {}
    spine: list[str] = []
    for element in opf.iter():
        name = _local(element.tag)
        if name == "item":
            identifier = element.attrib.get("id", "")
            href = element.attrib.get("href", "")
            if identifier and href:
                manifest[identifier] = href
        elif name == "itemref":
            spine.append(element.attrib.get("idref", ""))
    base = posixpath.dirname(opf_path)
    documents = [
        posixpath.normpath(posixpath.join(base, manifest[identifier]))
        for identifier in spine
        if identifier in manifest
    ]
    if not documents:
        raise ConversionError("EPUB 的 spine 中没有可读章节")
    return documents


def _read_documents(context: ConversionContext) -> list[tuple[str, str]]:
    try:
        archive = zipfile.ZipFile(context.source_path)
    except zipfile.BadZipFile as error:
        raise ConversionError("不是有效的 EPUB（zip 容器损坏）") from error
    with archive:
        check_archive_limits(archive, context.source_path, "EPUB")
        names = set(archive.namelist())
        if _DRM in names:
            raise ConversionError("该 EPUB 含 DRM 加密（META-INF/encryption.xml），不支持转换")
        documents: list[tuple[str, str]] = []
        for document in _spine_documents(archive):
            if document not in names:
                continue
            documents.append((document, archive.read(document).decode("utf-8", errors="replace")))
    if not documents:
        raise ConversionError("EPUB 中没有可读的章节内容")
    return documents


def read_chapters(context: ConversionContext) -> list[str]:
    return [content for _, content in _read_documents(context)]


def _embed_images(content: str, chapter_path: str, archive: zipfile.ZipFile) -> str:
    """把章节里指向包内图片的相对路径换成 data URI，保证单文件 HTML/Markdown 自包含。"""
    base = posixpath.dirname(chapter_path)

    def replace(match):
        prefix, quote, src = match.groups()
        stripped = src.strip()
        if not stripped or stripped.startswith(("data:", "http://", "https://", "//")):
            return match.group(0)
        relative = unquote(stripped.split("#", 1)[0].split("?", 1)[0])
        if not relative:
            return match.group(0)
        resolved = posixpath.normpath(posixpath.join(base, relative))
        try:
            blob = archive.read(resolved)
        except (KeyError, OSError):
            return match.group(0)
        mime = mimetypes.guess_type(resolved)[0] or "image/png"
        if not mime.startswith("image/"):
            return match.group(0)
        encoded = base64.b64encode(blob).decode("ascii")
        return f"{prefix}{quote}data:{mime};base64,{encoded}{quote}"

    return _IMG_SRC.sub(replace, content)


def _embedded_chapters(context: ConversionContext) -> list[str]:
    documents = _read_documents(context)
    with zipfile.ZipFile(context.source_path) as archive:
        return [_embed_images(content, path, archive) for path, content in documents]


def _sanitize_active_content(html: str) -> str:
    """EPUB 章节是不可信输入：HTML 合并输出里去掉脚本、事件处理属性与 javascript: 链接。"""
    cleaned = _SCRIPT_BLOCK.sub("", html)
    cleaned = _EVENT_HANDLER.sub("", cleaned)
    return _UNSAFE_URI_ATTR.sub("", cleaned)


def _body_of(xhtml: str) -> str:
    match = _BODY.search(xhtml)
    return match.group(1) if match else xhtml


class _MarkdownParser(HTMLParser):
    """XHTML → 极简 Markdown：标题/段落/列表/行内强调/链接/图片。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0
        self._links: list[str | None] = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif self._skip:
            return
        elif re.fullmatch(r"h[1-6]", tag):
            self.parts.append("\n\n" + "#" * int(tag[1]) + " ")
        elif tag == "p":
            self.parts.append("\n\n")
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag == "br":
            self.parts.append("\n")
        elif tag in ("strong", "b"):
            self.parts.append("**")
        elif tag in ("em", "i"):
            self.parts.append("*")
        elif tag == "a":
            href = dict(attrs).get("href") or ""
            href = href.strip()
            if href.startswith(("http://", "https://", "mailto:")):
                self._links.append(href)
                self.parts.append("[")
            else:
                self._links.append(None)
        elif tag == "img":
            attributes = dict(attrs)
            src = (attributes.get("src") or "").strip()
            alt = (attributes.get("alt") or "图片").replace("]", "\\]")
            if src.startswith(("data:image/", "http://", "https://")):
                self.parts.append(f"![{alt}]({src})")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in ("img", "br", "hr", "meta", "link", "input"):
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        elif tag in ("strong", "b"):
            self.parts.append("**")
        elif tag in ("em", "i"):
            self.parts.append("*")
        elif tag == "a" and self._links:
            href = self._links.pop()
            if href is not None:
                self.parts.append(f"]({href})")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)

    def markdown(self) -> str:
        text = "".join(self.parts)
        return re.sub(r"\n{3,}", "\n\n", text).strip()


def _to_markdown(xhtml: str) -> str:
    parser = _MarkdownParser()
    parser.feed(_body_of(xhtml))
    parser.close()
    return parser.markdown()


class EpubToTextConverter:
    def convert(self, context: ConversionContext) -> None:
        from .markup import html_to_text

        chapters = read_chapters(context)
        context.abort_if_requested()
        text = "\n\n".join(html_to_text(_body_of(chapter)).strip() for chapter in chapters).strip()
        if not text:
            raise ConversionError("EPUB 章节中没有可提取的文本")
        context.target_path.write_text(text, encoding="utf-8")


class EpubToMarkdownConverter:
    def convert(self, context: ConversionContext) -> None:
        chapters = _embedded_chapters(context)
        context.abort_if_requested()
        text = "\n\n".join(_to_markdown(chapter) for chapter in chapters).strip()
        if not text:
            raise ConversionError("EPUB 章节中没有可提取的文本")
        context.target_path.write_text(text, encoding="utf-8")


class EpubToHtmlConverter:
    def convert(self, context: ConversionContext) -> None:
        chapters = _embedded_chapters(context)
        context.abort_if_requested()
        body = "<hr>".join(_sanitize_active_content(_body_of(chapter)) for chapter in chapters)
        html = f'<!doctype html><html><head><meta charset="utf-8"></head><body>{body}</body></html>'
        context.target_path.write_text(html, encoding="utf-8")
