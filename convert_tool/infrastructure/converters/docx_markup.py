"""Word（.docx）→ Markdown / HTML：纯 python-docx 读取，不走 LibreOffice。

保留结构（标题层级、列表、粗体/斜体、表格），不保留视觉样式（字体、颜色、
页边距、文本框、图片）。图片不导出：单文件目标无法携带附件，需要图片时
请用「Word → PDF」或「Word → 纯文本」。
"""

from __future__ import annotations

from convert_tool.domain.exceptions import ConversionError

from .contracts import ConversionContext

HEADING_PREFIX = "heading"
LIST_BULLET = "list bullet"
LIST_NUMBER = "list number"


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


def _inline_markdown(paragraph) -> str:
    parts: list[str] = []
    for run in paragraph.runs:
        text = _escape_markdown(run.text)
        if not text.strip():
            parts.append(text)
            continue
        if run.bold and run.italic:
            parts.append(f"***{text}***")
        elif run.bold:
            parts.append(f"**{text}**")
        elif run.italic:
            parts.append(f"*{text}*")
        else:
            parts.append(text)
    return "".join(parts).strip()


def _inline_html(paragraph) -> str:
    parts: list[str] = []
    for run in paragraph.runs:
        text = _escape_html(run.text)
        if not text:
            continue
        if run.bold:
            text = f"<strong>{text}</strong>"
        if run.italic:
            text = f"<em>{text}</em>"
        parts.append(text)
    return "".join(parts)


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
        import docx

        try:
            document = docx.Document(str(context.source_path))
        except Exception as error:  # 损坏或非 docx 容器
            raise ConversionError(f"无法读取 Word 文档: {error}") from error
        context.target_path.write_text(docx_to_markdown(document), encoding="utf-8")


class DocxToHtmlConverter:
    def convert(self, context: ConversionContext) -> None:
        import docx

        try:
            document = docx.Document(str(context.source_path))
        except Exception as error:
            raise ConversionError(f"无法读取 Word 文档: {error}") from error
        html = docx_to_html(document, title=context.source_path.stem)
        context.target_path.write_text(html, encoding="utf-8")
