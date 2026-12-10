"""邮件（.eml）→ 文本 / Markdown / HTML：标准库解析，零依赖。

只提取主题、收发件、日期与正文；附件以文件名清单呈现，不落地成文件
（单文件输出无法承载附件树）。
"""

from __future__ import annotations

from email import policy
from email.parser import BytesParser
from html import escape

from convert_tool.domain.exceptions import ConversionError

from .contracts import ConversionContext

_HEADERS = ("From", "To", "Cc", "Date")


def _parse(context: ConversionContext):
    if not context.source_path.is_file():
        raise ConversionError("邮件文件不存在")
    with context.source_path.open("rb") as stream:
        return BytesParser(policy=policy.default).parse(stream)


def _body_text(message) -> str:
    from .markup import html_to_text

    if message.is_multipart():
        plain = None
        html = None
        for part in message.walk():
            disposition = str(part.get("Content-Disposition") or "")
            if "attachment" in disposition:
                continue
            if part.get_content_type() == "text/plain" and plain is None:
                plain = _payload(part)
            elif part.get_content_type() == "text/html" and html is None:
                html = _payload(part)
        if plain:
            return plain
        if html:
            return html_to_text(html)
        return ""
    payload = _payload(message)
    if message.get_content_type() == "text/html":
        return html_to_text(payload)
    return payload


def _payload(part) -> str:
    try:
        content = part.get_content()
    except (LookupError, ValueError):
        payload = part.get_payload(decode=True) or b""
        return payload.decode("utf-8", errors="replace")
    if isinstance(content, bytes):
        return content.decode("utf-8", errors="replace")
    return str(content)


def _attachments(message) -> list[str]:
    names: list[str] = []
    if not message.is_multipart():
        return names
    for part in message.walk():
        disposition = str(part.get("Content-Disposition") or "")
        filename = part.get_filename()
        if filename and "inline" not in disposition:
            names.append(str(filename))
    return names


def _metadata(message) -> list[tuple[str, str]]:
    rows: list[tuple[str, str]] = []
    for header in _HEADERS:
        value = message.get(header)
        if value:
            rows.append((header, str(value)))
    attachments = _attachments(message)
    if attachments:
        rows.append(("附件", "、".join(attachments)))
    return rows


class EmlToTextConverter:
    def convert(self, context: ConversionContext) -> None:
        message = _parse(context)
        context.abort_if_requested()
        lines = [f"Subject: {message.get('Subject') or ''}"]
        lines.extend(f"{name}: {value}" for name, value in _metadata(message))
        lines.append("")
        lines.append(_body_text(message).strip())
        context.target_path.write_text("\n".join(lines), encoding="utf-8")


class EmlToMarkdownConverter:
    def convert(self, context: ConversionContext) -> None:
        message = _parse(context)
        context.abort_if_requested()
        subject = str(message.get("Subject") or "（无主题）")
        lines = [f"# {subject}", ""]
        for name, value in _metadata(message):
            lines.append(f"- **{name}**：{value}")
        lines.extend(["", _body_text(message).strip(), ""])
        context.target_path.write_text("\n".join(lines), encoding="utf-8")


class EmlToHtmlConverter:
    def convert(self, context: ConversionContext) -> None:
        message = _parse(context)
        context.abort_if_requested()
        subject = escape(str(message.get("Subject") or "（无主题）"))
        rows = "".join(
            f"<li><strong>{escape(name)}</strong>：{escape(value)}</li>"
            for name, value in _metadata(message)
        )
        body = escape(_body_text(message).strip())
        html = (
            '<!doctype html><html><head><meta charset="utf-8"></head><body>'
            f"<h1>{subject}</h1><ul>{rows}</ul><pre>{body}</pre></body></html>"
        )
        context.target_path.write_text(html, encoding="utf-8")
