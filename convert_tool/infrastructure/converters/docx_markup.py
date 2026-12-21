"""Word（.docx）→ Markdown / HTML：纯 python-docx 读取，不走 LibreOffice。

保留结构（标题层级、列表、粗体/斜体、表格、外部超链接与内嵌图片），不保留
视觉样式（字体、颜色、页边距、文本框）。图片以自包含 data URI 输出在原始位置。
"""

from __future__ import annotations

import base64
from dataclasses import dataclass, field
from html import escape as _escape_attr

from .contracts import ConversionContext
from .input_guard import load_docx_document

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
_V = "{urn:schemas-microsoft-com:vml}"

HEADING_PREFIX = "heading"
LIST_BULLET = "list bullet"
LIST_NUMBER = "list number"


@dataclass
class _Node:
    kind: str  # text / break / image / link
    text: str = ""
    href: str = ""
    alt: str = ""
    bold: bool = False
    italic: bool = False
    children: list[_Node] = field(default_factory=list)


def heading_level(paragraph) -> int:
    name = (paragraph.style.name or "").strip().lower() if paragraph.style is not None else ""
    if name in ("title", "标题"):
        return 1
    if name.startswith(HEADING_PREFIX):
        tail = name.rsplit(" ", 1)[-1]
        if tail.isdigit():
            return max(1, min(int(tail), 6))
    if name.startswith("标题 "):
        tail = name.rsplit(" ", 1)[-1]
        if tail.isdigit():
            return max(1, min(int(tail), 6))
    return 0


def list_kind(paragraph) -> str:
    name = (paragraph.style.name or "").strip().lower() if paragraph.style is not None else ""
    if LIST_BULLET in name or "项目符号" in name:
        return "ul"
    if LIST_NUMBER in name or "编号" in name:
        return "ol"
    return ""


def _escape_markdown(text: str) -> str:
    for char in ("\\", "`", "*", "_", "[", "]"):
        text = text.replace(char, "\\" + char)
    return text


def _escape_html(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _flag_on(properties, name: str) -> bool:
    if properties is None:
        return False
    node = properties.find(f"{_W}{name}")
    if node is None:
        return False
    value = node.get(f"{_W}val")
    return value is None or value.lower() not in ("0", "false", "off")


def _image_alt(element, paragraph) -> str:
    for doc_pr in element.iter(f"{_WP}docPr"):
        alt = (doc_pr.get("descr") or "").strip()
        if alt:
            return alt
        name = (doc_pr.get("name") or "").strip()
        if name:
            return name
    return "图片"


def _drawing_images(element, paragraph) -> list[tuple[str, str]]:
    images: list[tuple[str, str]] = []
    alt = _image_alt(element, paragraph)
    for relationship_id in [
        *(blip.get(f"{_R}embed") for blip in element.iter(f"{_A}blip")),
        *(node.get(f"{_R}id") for node in element.iter(f"{_V}imagedata")),
    ]:
        if not relationship_id:
            continue
        try:
            part = paragraph.part.related_parts[relationship_id]
            blob = part.blob
            content_type = getattr(part, "content_type", "") or "image/png"
        except (KeyError, AttributeError):
            continue
        if not isinstance(blob, bytes) or not blob:
            continue
        if not content_type.startswith("image/"):
            content_type = "image/png"
        encoded = base64.b64encode(blob).decode("ascii")
        images.append((f"data:{content_type};base64,{encoded}", alt))
    return images


def _run_nodes(run_element, paragraph) -> list[_Node]:
    properties = run_element.find(f"{_W}rPr")
    bold = _flag_on(properties, "b")
    italic = _flag_on(properties, "i")
    nodes: list[_Node] = []
    buffer: list[str] = []

    def flush() -> None:
        if buffer:
            nodes.append(_Node("text", "".join(buffer), bold=bold, italic=italic))
            buffer.clear()

    for child in run_element:
        tag = child.tag
        if tag == f"{_W}t":
            buffer.append(child.text or "")
        elif tag == f"{_W}tab":
            buffer.append("\t")
        elif tag == f"{_W}noBreakHyphen":
            buffer.append("-")
        elif tag in (f"{_W}br", f"{_W}cr"):
            flush()
            nodes.append(_Node("break"))
        elif tag in (f"{_W}drawing", f"{_W}pict"):
            for src, alt in _drawing_images(child, paragraph):
                flush()
                nodes.append(_Node("image", href=src, alt=alt))
    flush()
    return nodes


def _walk_inline(parent, paragraph) -> list[_Node]:
    nodes: list[_Node] = []
    for child in parent:
        tag = child.tag
        if tag == f"{_W}r":
            nodes.extend(_run_nodes(child, paragraph))
        elif tag == f"{_W}hyperlink":
            relationship_id = child.get(f"{_R}id")
            href = ""
            if relationship_id:
                try:
                    relationship = paragraph.part.rels[relationship_id]
                    if relationship.is_external:
                        href = relationship.target_ref
                except (KeyError, AttributeError):
                    href = ""
            inner = _walk_inline(child, paragraph)
            if inner:
                nodes.append(_Node("link", href=href, children=inner))
        elif tag in (
            f"{_W}ins",
            f"{_W}smartTag",
            f"{_W}sdtContent",
            f"{_W}customXml",
            f"{_W}moveTo",
        ):
            nodes.extend(_walk_inline(child, paragraph))
    return nodes


def _markdown_node(node: _Node) -> str:
    if node.kind == "text":
        text = _escape_markdown(node.text)
        if not node.text.strip():
            return text
        if node.bold and node.italic:
            return f"***{text}***"
        if node.bold:
            return f"**{text}**"
        if node.italic:
            return f"*{text}*"
        return text
    if node.kind == "break":
        return "  \n"
    if node.kind == "image":
        alt = _escape_markdown(node.alt or "图片")
        return f"![{alt}]({node.href})"
    if node.kind == "link":
        inner = "".join(_markdown_node(child) for child in node.children)
        if node.href.startswith(("http://", "https://", "mailto:")):
            return f"[{inner}]({node.href})"
        return inner
    return ""


def _html_node(node: _Node) -> str:
    if node.kind == "text":
        text = _escape_html(node.text)
        if not node.text.strip():
            return text
        if node.bold:
            text = f"<strong>{text}</strong>"
        if node.italic:
            text = f"<em>{text}</em>"
        return text
    if node.kind == "break":
        return "<br>"
    if node.kind == "image":
        src = _escape_attr(node.href, quote=True)
        alt = _escape_attr(node.alt or "图片", quote=True)
        return f'<img src="{src}" alt="{alt}">'
    if node.kind == "link":
        inner = "".join(_html_node(child) for child in node.children)
        if node.href.startswith(("http://", "https://", "mailto:")):
            href = _escape_attr(node.href, quote=True)
            return f'<a href="{href}">{inner}</a>'
        return inner
    return ""


def _inline_markdown(paragraph) -> str:
    nodes = _walk_inline(paragraph._p, paragraph)
    return "".join(_markdown_node(node) for node in nodes).strip()


def _inline_html(paragraph) -> str:
    nodes = _walk_inline(paragraph._p, paragraph)
    return "".join(_html_node(node) for node in nodes)


def _table_rows(table) -> list[list[str]]:
    return [[cell.text.strip().replace("\n", " ") for cell in row.cells] for row in table.rows]


def _chrome_lines(document) -> list[str]:
    """正文为空时兜底：只有页眉/页脚的 Word 转 Markdown/HTML 也不该得到空文件。"""
    from .text import _chrome_lines as chrome_lines

    headers, footers = chrome_lines(document)
    return [*headers, *footers]


def docx_to_markdown(document) -> str:
    lines: list[str] = []
    previous_was_list = False
    current_list_kind = ""

    def blank_line() -> None:
        if lines and lines[-1] != "":
            lines.append("")

    for block in document.iter_inner_content():
        if type(block).__name__ == "Table":
            blank_line()
            rows = _table_rows(block)
            if not rows:
                continue
            header, body = rows[0], rows[1:]
            lines.append("| " + " | ".join(header) + " |")
            lines.append("| " + " | ".join("---" for _ in header) + " |")
            for row in body:
                lines.append("| " + " | ".join(row) + " |")
            lines.append("")
            previous_was_list = False
            current_list_kind = ""
            continue

        text = _inline_markdown(block)
        if not text:
            blank_line()
            previous_was_list = False
            continue
        level = heading_level(block)
        if level:
            blank_line()
            lines.append(f"{'#' * level} {text}")
            lines.append("")
            previous_was_list = False
            current_list_kind = ""
            continue
        kind = list_kind(block)
        if kind:
            if current_list_kind and current_list_kind != kind:
                blank_line()  # 无序转有序要空行，否则会被并进同一个列表
            lines.append(f"- {text}" if kind == "ul" else f"1. {text}")
            previous_was_list = True
            current_list_kind = kind
            continue
        current_list_kind = ""
        if previous_was_list:
            blank_line()
        lines.append(text)
        lines.append("")
        previous_was_list = False

    if not any(line.strip() for line in lines):
        for text in _chrome_lines(document):
            lines.append(text)
            lines.append("")
    return "\n".join(lines).strip() + "\n"


def docx_to_html(document, title: str = "文档") -> str:
    body: list[str] = []
    in_list: str | None = None

    def close_list() -> None:
        nonlocal in_list
        if in_list is not None:
            body.append(f"</{in_list}>")
            in_list = None

    for block in document.iter_inner_content():
        if type(block).__name__ == "Table":
            close_list()
            rows = _table_rows(block)
            if not rows:
                continue
            header, body_rows = rows[0], rows[1:]
            body.append("<table>")
            body.append(
                "<thead><tr>"
                + "".join(f"<th>{_escape_html(c)}</th>" for c in header)
                + "</tr></thead>"
            )
            body.append("<tbody>")
            for row in body_rows:
                body.append("<tr>" + "".join(f"<td>{_escape_html(c)}</td>" for c in row) + "</tr>")
            body.append("</tbody>")
            body.append("</table>")
            continue

        text = _inline_html(block)
        if not text.strip():
            close_list()
            continue
        level = heading_level(block)
        if level:
            close_list()
            body.append(f"<h{level}>{text}</h{level}>")
            continue
        kind = list_kind(block)
        if kind:
            if in_list != kind:
                close_list()
                body.append(f"<{kind}>")
                in_list = kind
            body.append(f"<li>{text}</li>")
            continue
        close_list()
        body.append(f"<p>{text}</p>")
    close_list()

    if not body:
        for text in _chrome_lines(document):
            body.append(f"<p>{_escape_html(text)}</p>")
    content = "\n".join(body)
    return (
        "<!DOCTYPE html>\n"
        '<html lang="zh-CN">\n<head>\n<meta charset="utf-8" />\n'
        f"<title>{_escape_html(title)}</title>\n"
        "<style>body{max-width:900px;margin:2em auto;line-height:1.7;font-family:system-ui,sans-serif}"
        "table{border-collapse:collapse}th,td{border:1px solid #ccc;padding:4px 8px}</style>\n"
        "</head>\n<body>\n"
        f"{content}\n"
        "</body>\n</html>\n"
    )


class DocxToMarkdownConverter:
    def convert(self, context: ConversionContext) -> None:
        document = load_docx_document(context.source_path)
        context.target_path.write_text(docx_to_markdown(document), encoding="utf-8")


class DocxToHtmlConverter:
    def convert(self, context: ConversionContext) -> None:
        document = load_docx_document(context.source_path)
        html = docx_to_html(document, title=context.source_path.stem)
        context.target_path.write_text(html, encoding="utf-8")
