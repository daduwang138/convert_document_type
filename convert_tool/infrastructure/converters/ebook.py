"""电子书（.epub）→ 文本 / Markdown / HTML：zipfile + ElementTree，零依赖。

EPUB 是「zip 容器 + OPF 清单 + XHTML 章节」。这里按 spine 顺序读取章节正文，
不还原排版与图片；带 DRM 的 EPUB 直接拒绝（法律风险）。
"""

from __future__ import annotations

import posixpath
import re
import zipfile
from html.parser import HTMLParser
from xml.etree import ElementTree

from convert_tool.domain.exceptions import ConversionError

from .contracts import ConversionContext
from .input_guard import check_archive_limits

_CONTAINER = "META-INF/container.xml"
_DRM = "META-INF/encryption.xml"
_BODY = re.compile(r"<body[^>]*>(.*)</body>", re.IGNORECASE | re.DOTALL)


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


def read_chapters(context: ConversionContext) -> list[str]:
    try:
        archive = zipfile.ZipFile(context.source_path)
    except zipfile.BadZipFile as error:
        raise ConversionError("不是有效的 EPUB（zip 容器损坏）") from error
    with archive:
        check_archive_limits(archive, context.source_path, "EPUB")
        names = set(archive.namelist())
        if _DRM in names:
            raise ConversionError("该 EPUB 含 DRM 加密（META-INF/encryption.xml），不支持转换")
        chapters: list[str] = []
        for document in _spine_documents(archive):
            if document not in names:
                continue
            chapters.append(archive.read(document).decode("utf-8", errors="replace"))
    if not chapters:
        raise ConversionError("EPUB 中没有可读的章节内容")
    return chapters


def _body_of(xhtml: str) -> str:
    match = _BODY.search(xhtml)
    return match.group(1) if match else xhtml


class _MarkdownParser(HTMLParser):
    """XHTML → 极简 Markdown：标题/段落/列表/行内强调。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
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

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1
        elif tag in ("strong", "b"):
            self.parts.append("**")
        elif tag in ("em", "i"):
            self.parts.append("*")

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
        chapters = read_chapters(context)
        context.abort_if_requested()
        text = "\n\n".join(_to_markdown(chapter) for chapter in chapters).strip()
        if not text:
            raise ConversionError("EPUB 章节中没有可提取的文本")
        context.target_path.write_text(text, encoding="utf-8")


class EpubToHtmlConverter:
    def convert(self, context: ConversionContext) -> None:
        chapters = read_chapters(context)
        context.abort_if_requested()
        body = "<hr>".join(_body_of(chapter) for chapter in chapters)
        html = f'<!doctype html><html><head><meta charset="utf-8"></head><body>{body}</body></html>'
        context.target_path.write_text(html, encoding="utf-8")
