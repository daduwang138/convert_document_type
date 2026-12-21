"""Markdown → JSON（AST）与 Markdown → LaTeX（.tex 源文件）。

两条输出共用同一份块级 AST，避免「JSON 一套解析、LaTeX 又一套解析」导致两种结果不一致：
先 `parse_markdown()` 出一个有序块列表，再分别有 `render_json()` / `render_latex()`。

设计取舍：
- 行号随块一起输出，便于回溯原文（转换报错时能定位）；
- 公式 `$...$` / `$$...$$` 原样透传，不改写、不渲染成图片——交给下游 LaTeX 引擎；
- 不做 HTML 实体转义：JSON 里就是原文，LaTeX 里按 TeX 规则转义；
- 只实现 GFM 常用子集（标题/段落/列表/引用/代码/表格/分隔线/公式），其余按普通段落处理，
  宁可退化也不猜格式。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from html import escape
from urllib.parse import urlsplit

from convert_tool.domain.exceptions import ConversionError

from .contracts import ConversionContext

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_BULLET = re.compile(r"^(\s*)[-*+]\s+(.*)$")
_ORDERED = re.compile(r"^(\s*)(\d+)[.)]\s+(.*)$")
_RULE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
_SETEXT = re.compile(r"^\s*(=+|-+)\s*$")
_FENCE = re.compile(r"^\s*```(.*)$")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_MATH_BLOCK = re.compile(r"^\s*\$\$\s*(.*?)\s*\$\$\s*$")
_TITLE_PART = r"""(?:\s+(?:"([^"]*)"|'([^']*)'))?"""
_LINK = re.compile(r"\[([^\]]*)\]\(\s*([^)\s]+)" + _TITLE_PART + r"\s*\)")
_IMAGE = re.compile(r"!\[([^\]]*)\]\(\s*([^)\s]+)" + _TITLE_PART + r"\s*\)")
_LINKED_IMAGE = re.compile(r"\[!\[([^\]]*)\]\(([^)\s]+)\)\]\(([^)\s]+)\)")
_ANGLE_AUTOLINK = re.compile(r"<((?:https?://|mailto:)[^>\s]+)>")
_BARE_AUTOLINK = re.compile(
    r"(?<![A-Za-z0-9])(?:https?://|www\.)[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+"
)
_CODE_SPAN = re.compile(r"`([^`]+)`")
_STRONG = re.compile(r"\*\*(.+?)\*\*|__(.+?)__")
_STRIKE = re.compile(r"~~(.+?)~~")
_EM = re.compile(r"(?<![*\w])\*([^*]+)\*(?!\*)|(?<![_\w])_([^_]+)_(?!_)")
_MATH_INLINE = re.compile(r"(?<!\$)\$([^$]+)\$(?!\$)")
_CJK = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")


@dataclass
class Inline:
    kind: str  # text / strong / em / strike / code / br / link / image / math
    text: str = ""
    href: str = ""
    target: str = ""
    title: str = ""

    def as_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {"type": self.kind, "text": self.text}
        if self.href:
            payload["href"] = self.href
        if self.target:
            payload["target"] = self.target
        if self.title:
            payload["title"] = self.title
        return payload


@dataclass
class Block:
    kind: str  # heading / paragraph / list / code / table / quote / rule / math
    line: int
    text: str = ""
    level: int = 0
    lang: str = ""
    ordered: bool = False
    first: int = 1
    items: list[list[Inline]] = field(default_factory=list)
    header: list[str] = field(default_factory=list)
    aligns: list[str] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)
    inlines: list[list[Inline]] = field(default_factory=list)
    list_depths: list[int] = field(default_factory=list)
    list_ordered: list[bool] = field(default_factory=list)
    list_tasks: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {"type": self.kind, "line": self.line}
        if self.kind == "heading":
            payload["level"] = self.level
            payload["text"] = self.text
            payload["inlines"] = [span.as_dict() for span in self.inlines[0]]
        elif self.kind == "paragraph":
            payload["text"] = self.text
            payload["inlines"] = [span.as_dict() for span in self.inlines[0]]
        elif self.kind == "list":
            payload["ordered"] = self.ordered
            if self.ordered:
                payload["start"] = self.first
            payload["items"] = [[span.as_dict() for span in item] for item in self.inlines]
            if self.list_depths and any(self.list_depths):
                payload["depths"] = list(self.list_depths)
            if self.list_ordered and any(item != self.ordered for item in self.list_ordered):
                payload["item_ordered"] = list(self.list_ordered)
            if self.list_tasks and any(self.list_tasks):
                payload["tasks"] = list(self.list_tasks)
        elif self.kind == "code":
            payload["lang"] = self.lang
            payload["text"] = self.text
        elif self.kind == "table":
            payload["header"] = list(self.header)
            payload["aligns"] = list(self.aligns)
            payload["rows"] = [list(row) for row in self.rows]
        elif self.kind in ("quote", "math"):
            payload["text"] = self.text
        return payload


def _trim_autolink(url: str) -> str:
    trailing = "?!.,:;*_~。，、；：！？）》】"
    while url and url[-1] in trailing:
        url = url[:-1]
    while url.endswith(")") and url.count(")") > url.count("("):
        url = url[:-1]
    return url


def parse_inline(text: str) -> list[Inline]:
    """把一行文本拆成行内片段；未匹配到任何语法时返回单个 text。"""
    out: list[Inline] = []
    buffer: list[str] = []
    index = 0

    def flush() -> None:
        if buffer:
            out.append(Inline("text", "".join(buffer)))
            buffer.clear()

    patterns = (
        ("code", _CODE_SPAN),
        ("strong", _STRONG),
        ("math", _MATH_INLINE),
        ("em", _EM),
        ("strike", _STRIKE),
        ("angle_autolink", _ANGLE_AUTOLINK),
        ("linked_image", _LINKED_IMAGE),
        ("image", _IMAGE),
        ("link", _LINK),
        ("autolink", _BARE_AUTOLINK),
    )
    while index < len(text):
        match = None
        kind = ""
        for candidate_kind, pattern in patterns:
            found = pattern.match(text, index)
            if found and found.end() > index:
                match, kind = found, candidate_kind
                break
        if not match:
            buffer.append(text[index])
            index += 1
            continue
        flush()
        next_index = match.end()
        if kind == "link":
            title = (match.group(3) or match.group(4) or "") if match.lastindex else ""
            out.append(Inline("link", match.group(1), match.group(2), title=title))
        elif kind == "angle_autolink":
            text = match.group(1)
            out.append(Inline("link", text, text))
        elif kind == "autolink":
            url = _trim_autolink(match.group(0))
            if url:
                href = url if url.startswith(("http://", "https://")) else f"http://{url}"
                out.append(Inline("link", url, href))
                next_index = match.start() + len(url)
            else:
                out.append(Inline("text", match.group(0)))
        elif kind == "linked_image":
            out.append(Inline("image", match.group(1), match.group(2), match.group(3)))
        elif kind == "image":
            title = (match.group(3) or match.group(4) or "") if match.lastindex else ""
            out.append(Inline("image", match.group(1), match.group(2), title=title))
        elif kind == "strong":
            out.append(Inline("strong", match.group(1) or match.group(2) or ""))
        elif kind == "em":
            out.append(Inline("em", match.group(1) or match.group(2) or ""))
        elif kind == "strike":
            out.append(Inline("strike", match.group(1)))
        else:
            out.append(Inline(kind, match.group(1)))
        index = next_index
    flush()
    return out or [Inline("text", "")]


def _split_row(line: str) -> list[str]:
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|"):
        body = body[:-1]
    cells: list[str] = []
    current: list[str] = []
    escaped = False
    for char in body:
        if escaped:
            current.append(char)
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if char == "|":
            cells.append("".join(current).strip())
            current = []
            continue
        current.append(char)
    cells.append("".join(current).strip())
    return cells


def _aligns(separator: str) -> list[str]:
    out: list[str] = []
    for cell in _split_row(separator):
        left, right = cell.startswith(":"), cell.endswith(":")
        out.append("center" if left and right else "right" if right else "left")
    return out


def _append_continuation(inlines: list[Inline], continuation: str) -> list[Inline]:
    """把续行文本接到上一项末尾，保留已有行内格式，并在两行之间补一个空格。"""
    extra = parse_inline(continuation)
    if not extra:
        return inlines
    if inlines and inlines[-1].kind == "text" and extra[0].kind == "text":
        merged = Inline("text", f"{inlines[-1].text} {extra[0].text}")
        return [*inlines[:-1], merged, *extra[1:]]
    first = extra[0]
    extra[0] = Inline(first.kind, f" {first.text}", first.href, first.target, first.title)
    return [*inlines, *extra]


def parse_markdown(source: str) -> list[Block]:
    lines = source.splitlines()
    blocks: list[Block] = []
    index = 0
    total = len(lines)

    while index < total:
        line = lines[index]
        stripped = line.strip()
        if not stripped:
            index += 1
            continue

        fence = _FENCE.match(line)
        if fence:
            lang = fence.group(1).strip()
            start = index + 1
            index += 1
            body: list[str] = []
            while index < total and not lines[index].strip().startswith("```"):
                body.append(lines[index])
                index += 1
            index += 1  # 跳过结束围栏
            blocks.append(Block("code", start, text="\n".join(body), lang=lang))
            continue

        math_block = _MATH_BLOCK.match(line)
        if math_block:
            blocks.append(Block("math", index + 1, text=math_block.group(1)))
            index += 1
            continue

        if stripped.startswith("$$"):
            start = index + 1
            remainder = stripped[2:].strip()
            math_lines: list[str] = [remainder] if remainder else []
            index += 1
            while index < total:
                current = lines[index]
                if current.strip().endswith("$$"):
                    closing = current.rstrip()[:-2].rstrip()
                    if closing:
                        math_lines.append(closing)
                    index += 1
                    break
                math_lines.append(current)
                index += 1
            blocks.append(Block("math", start, text="\n".join(math_lines).strip()))
            continue

        heading = _HEADING.match(line)
        if heading:
            text = heading.group(2)
            blocks.append(
                Block(
                    "heading",
                    index + 1,
                    text=text,
                    level=len(heading.group(1)),
                    inlines=[parse_inline(text)],
                )
            )
            index += 1
            continue

        if _RULE.match(line):
            blocks.append(Block("rule", index + 1))
            index += 1
            continue

        if stripped.startswith(">"):
            start = index + 1
            quoted: list[str] = []
            while index < total and lines[index].strip().startswith(">"):
                quoted.append(lines[index].strip().lstrip(">").strip())
                index += 1
            blocks.append(Block("quote", start, text="\n".join(quoted)))
            continue

        if "|" in stripped and index + 1 < total and _TABLE_SEP.match(lines[index + 1]):
            start = index + 1
            header = _split_row(stripped)
            aligns = _aligns(lines[index + 1])
            index += 2
            rows: list[list[str]] = []
            while index < total and "|" in lines[index] and lines[index].strip():
                rows.append(_split_row(lines[index]))
                index += 1
            width = len(header)
            blocks.append(
                Block(
                    "table",
                    start,
                    header=header,
                    aligns=(aligns + ["left"] * width)[:width],
                    rows=[(row + [""] * width)[:width] for row in rows],
                )
            )
            continue

        bullet = _BULLET.match(line)
        ordered = _ORDERED.match(line)
        if bullet or ordered:
            start = index + 1
            first_ordered = ordered is not None
            begin = int(ordered.group(2)) if ordered else 1
            items: list[list[Inline]] = []
            depths: list[int] = []
            kinds: list[bool] = []
            tasks: list[str] = []
            indent_stack: list[int] = []
            while index < total:
                current = lines[index]
                bullet_item = _BULLET.match(current)
                ordered_item = _ORDERED.match(current)
                if not bullet_item and not ordered_item:
                    if current.strip() and current.startswith(("  ", "\t")) and items:
                        # 续行：解析成 Inline 后追加，保留加粗/斜体/代码/链接格式。
                        items[-1] = _append_continuation(items[-1], current.strip())
                        index += 1
                        continue
                    break
                match = bullet_item or ordered_item
                assert match is not None
                raw_indent = match.group(1).replace("\t", "    ")
                indent = len(raw_indent)
                if not indent_stack:
                    indent_stack.append(indent)
                    depth = 0
                elif indent > indent_stack[-1]:
                    indent_stack.append(indent)
                    depth = len(indent_stack) - 1
                else:
                    while len(indent_stack) > 1 and indent < indent_stack[-1]:
                        indent_stack.pop()
                    depth = len(indent_stack) - 1
                if bullet_item is not None:
                    item_text = bullet_item.group(2)
                else:
                    assert ordered_item is not None
                    item_text = ordered_item.group(3)
                task = ""
                task_match = re.match(r"^\[([ xX])\]\s+(.*)$", item_text)
                if task_match:
                    task = "checked" if task_match.group(1).lower() == "x" else "unchecked"
                    item_text = task_match.group(2)
                items.append(parse_inline(item_text))
                depths.append(depth)
                kinds.append(ordered_item is not None)
                tasks.append(task)
                index += 1
            blocks.append(
                Block(
                    "list",
                    start,
                    ordered=first_ordered,
                    first=begin,
                    inlines=items,
                    list_depths=depths,
                    list_ordered=kinds,
                    list_tasks=tasks,
                )
            )
            continue

        # Setext 标题：普通文本行后紧跟 === 或 ---。
        if index + 1 < total:
            setext = _SETEXT.match(lines[index + 1])
            if setext:
                level = 1 if setext.group(1).startswith("=") else 2
                blocks.append(
                    Block(
                        "heading",
                        index + 1,
                        text=stripped,
                        level=level,
                        inlines=[parse_inline(stripped)],
                    )
                )
                index += 2
                continue

        paragraph_lines: list[tuple[str, bool]] = []
        start = index + 1
        while index < total:
            current = lines[index]
            if not current.strip():
                break
            if (
                _HEADING.match(current)
                or _FENCE.match(current)
                or _RULE.match(current)
                or _BULLET.match(current)
                or _ORDERED.match(current)
                or current.strip().startswith(">")
            ):
                break
            hard_break = current.endswith("  ") or current.rstrip().endswith("\\")
            content = current.rstrip()
            if content.endswith("\\"):
                content = content[:-1]
            paragraph_lines.append((content.strip(), hard_break))
            index += 1
        text = " ".join(content for content, _ in paragraph_lines)
        inline_nodes: list[Inline] = []
        for position, (content, _) in enumerate(paragraph_lines):
            if position:
                previous_hard = paragraph_lines[position - 1][1]
                inline_nodes.append(Inline("br") if previous_hard else Inline("text", " "))
            inline_nodes.extend(parse_inline(content))
        blocks.append(Block("paragraph", start, text=text, inlines=[inline_nodes]))

    return blocks


def render_json(blocks: list[Block], source_name: str = "") -> str:
    payload = {
        "version": 1,
        "generator": "convert_tool",
        "source": source_name,
        "block_count": len(blocks),
        "blocks": [block.as_dict() for block in blocks],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


_LATEX_ESCAPES = {
    "\\": r"\textbackslash{}",
    "&": r"\&",
    "%": r"\%",
    "#": r"\#",
    "_": r"\_",
    "$": r"\$",
    "{": r"\{",
    "}": r"\}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}


def escape_latex(text: str) -> str:
    return "".join(_LATEX_ESCAPES.get(char, char) for char in text)


def _inline_latex(spans: list[Inline]) -> str:
    out: list[str] = []
    for span in spans:
        if span.kind == "code":
            out.append(r"\texttt{" + escape_latex(span.text) + "}")
        elif span.kind == "strong":
            out.append(r"\textbf{" + escape_latex(span.text) + "}")
        elif span.kind == "em":
            out.append(r"\emph{" + escape_latex(span.text) + "}")
        elif span.kind == "strike":
            out.append(r"\sout{" + escape_latex(span.text) + "}")
        elif span.kind == "br":
            out.append(r"\newline{}")
        elif span.kind == "link":
            if span.href.startswith(("http://", "https://", "mailto:")):
                out.append(
                    r"\href{" + escape_latex(span.href) + "}{" + escape_latex(span.text) + "}"
                )
            else:
                out.append(escape_latex(span.text))
        elif span.kind == "image":
            if _safe_image_source(span.href):
                graphic = r"\includegraphics[width=\linewidth]{" + escape_latex(span.href) + "}"
                if span.target.startswith(("http://", "https://", "mailto:")):
                    graphic = r"\href{" + escape_latex(span.target) + "}{" + graphic + "}"
                out.append(graphic)
            else:
                out.append(escape_latex(span.text))
        elif span.kind == "math":
            out.append("$" + span.text + "$")
        else:
            out.append(escape_latex(span.text))
    return "".join(out)


def _table_latex(block: Block) -> list[str]:
    spec = "".join({"center": "c", "right": "r"}.get(align, "l") for align in block.aligns)
    out = [r"\begin{table}[htbp]", r"\centering", r"\begin{tabular}{" + spec + "}", r"\toprule"]
    out.append(" & ".join(escape_latex(cell) for cell in block.header) + r" \\")
    out.append(r"\midrule")
    for row in block.rows:
        out.append(" & ".join(escape_latex(cell) for cell in row) + r" \\")
    out.extend([r"\bottomrule", r"\end{tabular}", r"\end{table}"])
    return out


def _latex_list_lines(block: Block) -> list[str]:
    count = len(block.inlines)
    depths = block.list_depths if len(block.list_depths) == count else [0] * count
    kinds = block.list_ordered if len(block.list_ordered) == count else [block.ordered] * count
    tasks = block.list_tasks if len(block.list_tasks) == count else [""] * count
    lines: list[str] = []
    stack: list[str] = []
    for item, depth, ordered, task in zip(block.inlines, depths, kinds, tasks, strict=True):
        tag = "enumerate" if ordered else "itemize"
        while len(stack) > depth + 1:
            lines.append(rf"\end{{{stack.pop()}}}")
        if len(stack) == depth + 1 and stack[-1] != tag:
            lines.append(rf"\end{{{stack.pop()}}}")
        if len(stack) < depth + 1:
            lines.append(rf"\begin{{{tag}}}")
            stack.append(tag)
        marker = {"checked": "[x] ", "unchecked": "[ ] "}.get(task, "")
        lines.append(r"\item " + marker + _inline_latex(item))
    while stack:
        lines.append(rf"\end{{{stack.pop()}}}")
    return lines


def render_latex(blocks: list[Block], title: str = "") -> str:
    chinese = any(_CJK.search(block.text) for block in blocks if block.text)
    document_class = r"\documentclass[UTF8]{ctexart}" if chinese else r"\documentclass{article}"
    lines = [
        document_class,
        r"\usepackage{graphicx}",
        r"\usepackage{booktabs}",
        r"\usepackage[normalem]{ulem}",
        r"\usepackage{hyperref}",
        r"\usepackage{amsmath}",
    ]
    if title:
        lines.append(r"\title{" + escape_latex(title) + "}")
    lines.extend([r"\begin{document}", r"\maketitle" if title else ""])

    title_used = False
    for block in blocks:
        if block.kind == "list":
            lines.extend(_latex_list_lines(block))
            continue

        if block.kind == "heading":
            # 一级标题已经用 \title 输出过，不再重复成 \section
            if title and block.level == 1 and not title_used and block.text == title:
                title_used = True
                continue
            command = {
                1: "section",
                2: "subsection",
                3: "subsubsection",
                4: "paragraph",
                5: "subparagraph",
                6: "subparagraph",
            }[min(block.level, 6)]
            body = _inline_latex(block.inlines[0]) if block.inlines else escape_latex(block.text)
            if command in ("paragraph", "subparagraph"):
                lines.extend(["", rf"\{command}*{{{body}}}"])
            else:
                lines.extend(["", rf"\{command}{{{body}}}"])
        elif block.kind == "paragraph":
            lines.extend(
                ["", _inline_latex(block.inlines[0]) if block.inlines else escape_latex(block.text)]
            )
        elif block.kind == "code":
            lines.extend(["", r"\begin{verbatim}", block.text, r"\end{verbatim}"])
        elif block.kind == "math":
            lines.extend(["", r"\[", block.text, r"\]"])
        elif block.kind == "quote":
            lines.extend(["", r"\begin{quote}", escape_latex(block.text), r"\end{quote}"])
        elif block.kind == "rule":
            lines.extend(["", r"\hrule"])
        elif block.kind == "table":
            lines.append("")
            lines.extend(_table_latex(block))
    lines.extend([r"\end{document}", ""])
    return "\n".join(line for line in lines if line is not None)


_HTML_CSS = """
body{font-family:"Microsoft YaHei",system-ui,sans-serif;max-width:900px;margin:32px auto;
padding:0 20px;line-height:1.75;color:#1f2328}
h1,h2,h3,h4,h5,h6{line-height:1.35;margin:1.4em 0 .6em}
h1{font-size:1.9em}h2{font-size:1.5em}h3{font-size:1.25em}
p{margin:.7em 0;text-align:justify}
table{border-collapse:collapse;margin:1em 0;width:auto;max-width:100%}
th,td{border:1px solid #d0d7de;padding:6px 10px;font-size:.95em;vertical-align:top}
th{background:#f6f8fa;font-weight:600}
code{background:#f6f8fa;padding:.1em .35em;border-radius:3px;font-size:.9em}
pre{background:#f6f8fa;padding:12px 14px;border-radius:6px;overflow:auto}
pre code{background:none;padding:0}
blockquote{margin:1em 0;padding:.4em 1em;border-left:4px solid #d0d7de;color:#57606a}
hr{border:0;border-top:1px solid #d0d7de;margin:2em 0}
.math{font-family:"Cambria Math",serif;text-align:center;margin:1em 0;font-size:1.05em}
a{color:#0969da}
"""


def _safe_image_source(source: str) -> bool:
    """只允许相对/本地路径、http(s) 与 data:image，拒绝 javascript:/file: 等。"""
    candidate = source.strip()
    if not candidate:
        return False
    lowered = candidate.lower()
    if lowered.startswith("data:"):
        return lowered.startswith("data:image/")
    parsed = urlsplit(candidate)
    if not parsed.scheme:
        return True
    if parsed.scheme in ("http", "https"):
        return True
    # Windows 盘符路径（C:\...）urlsplit 会误判为 scheme，单字母视为本地路径。
    return len(parsed.scheme) == 1


def _inline_html(spans: list[Inline]) -> str:
    out: list[str] = []
    for span in spans:
        text = escape(span.text)
        if span.kind == "strong":
            out.append(f"<strong>{text}</strong>")
        elif span.kind == "em":
            out.append(f"<em>{text}</em>")
        elif span.kind == "strike":
            out.append(f"<s>{text}</s>")
        elif span.kind == "br":
            out.append("<br>")
        elif span.kind == "code":
            out.append(f"<code>{text}</code>")
        elif span.kind == "link":
            if span.href.startswith(("http://", "https://", "mailto:")):
                title = f' title="{escape(span.title, quote=True)}"' if span.title else ""
                out.append(f'<a href="{escape(span.href, quote=True)}"{title}>{text}</a>')
            else:
                out.append(text)
        elif span.kind == "image":
            if _safe_image_source(span.href):
                title = f' title="{escape(span.title, quote=True)}"' if span.title else ""
                image_tag = f'<img src="{escape(span.href, quote=True)}" alt="{text}"{title}>'
                if span.target.startswith(("http://", "https://", "mailto:")):
                    image_tag = f'<a href="{escape(span.target, quote=True)}">{image_tag}</a>'
                out.append(image_tag)
            else:
                out.append(text)
        elif span.kind == "math":
            out.append(f'<span class="math-inline">${escape(span.text)}$</span>')
        else:
            out.append(text)
    return "".join(out)


def _list_html(block: Block) -> str:
    count = len(block.inlines)
    depths = block.list_depths if len(block.list_depths) == count else [0] * count
    kinds = block.list_ordered if len(block.list_ordered) == count else [block.ordered] * count
    tasks = block.list_tasks if len(block.list_tasks) == count else [""] * count
    out: list[str] = []
    stack: list[dict[str, object]] = []
    for item, depth, ordered, task in zip(block.inlines, depths, kinds, tasks, strict=True):
        tag = "ol" if ordered else "ul"
        while len(stack) > depth + 1:
            top = stack.pop()
            if top["li_open"]:
                out.append("</li>")
            out.append(f"</{top['tag']}>")
        if len(stack) == depth + 1 and stack[-1]["tag"] != tag:
            top = stack.pop()
            if top["li_open"]:
                out.append("</li>")
            out.append(f"</{top['tag']}>")
        if len(stack) < depth + 1:
            start = ""
            if tag == "ol" and not stack and block.ordered and block.first != 1:
                start = f' start="{block.first}"'
            out.append(f"<{tag}{start}>")
            stack.append({"tag": tag, "li_open": False})
        elif stack[-1]["li_open"]:
            out.append("</li>")
        prefix = (
            f'<span class="task-box">{"☑" if task == "checked" else "☐"}</span> ' if task else ""
        )
        out.append("<li>" + prefix + _inline_html(item))
        stack[-1]["li_open"] = True
    while stack:
        top = stack.pop()
        if top["li_open"]:
            out.append("</li>")
        out.append(f"</{top['tag']}>")
    return "".join(out)


def render_html(blocks: list[Block], title: str = "") -> str:
    """块级 AST → 语义 HTML5（表格是真 <table>，不是截图或绝对定位）。"""
    out: list[str] = []
    for block in blocks:
        if block.kind == "list":
            out.append(_list_html(block))
            continue

        if block.kind == "heading":
            body = _inline_html(block.inlines[0]) if block.inlines else escape(block.text)
            out.append(f"<h{block.level}>{body}</h{block.level}>")
        elif block.kind == "paragraph":
            body = _inline_html(block.inlines[0]) if block.inlines else escape(block.text)
            out.append(f"<p>{body}</p>")
        elif block.kind == "code":
            lang_class = f' class="language-{escape(block.lang)}"' if block.lang else ""
            out.append(f"<pre><code{lang_class}>{escape(block.text)}</code></pre>")
        elif block.kind == "quote":
            out.append(f"<blockquote>{escape(block.text)}</blockquote>")
        elif block.kind == "rule":
            out.append("<hr>")
        elif block.kind == "math":
            out.append(f'<div class="math">{escape(block.text)}</div>')
        elif block.kind == "table":
            head = "".join(
                f'<th style="text-align:{align}">{_inline_html(parse_inline(cell))}</th>'
                for cell, align in zip(block.header, block.aligns, strict=False)
            )
            rows = "\n".join(
                "<tr>"
                + "".join(
                    f'<td style="text-align:{align}">{_inline_html(parse_inline(cell))}</td>'
                    for cell, align in zip(row, block.aligns, strict=False)
                )
                + "</tr>"
                for row in block.rows
            )
            out.append(
                f"<table>\n<thead><tr>{head}</tr></thead>\n<tbody>\n{rows}\n</tbody>\n</table>"
            )

    head_title = f"<title>{escape(title)}</title>\n" if title else ""
    return (
        '<!doctype html>\n<html lang="zh-CN"><head><meta charset="utf-8">\n'
        f"{head_title}<style>{_HTML_CSS}</style></head>\n<body>\n"
        + "\n".join(out)
        + "\n</body></html>\n"
    )


class MarkdownToJsonConverter:
    def convert(self, context: ConversionContext) -> None:
        source = context.source_path.read_text(encoding="utf-8", errors="replace")
        context.abort_if_requested()
        blocks = parse_markdown(source)
        if not blocks:
            raise ConversionError("Markdown 中没有可解析的内容")
        context.target_path.write_text(
            render_json(blocks, context.source_path.name), encoding="utf-8"
        )


class MarkdownToLatexConverter:
    def convert(self, context: ConversionContext) -> None:
        source = context.source_path.read_text(encoding="utf-8", errors="replace")
        context.abort_if_requested()
        blocks = parse_markdown(source)
        if not blocks:
            raise ConversionError("Markdown 中没有可解析的内容")
        title = ""
        for block in blocks:
            if block.kind == "heading" and block.level == 1:
                title = block.text
                break
        context.target_path.write_text(render_latex(blocks, title), encoding="utf-8")
