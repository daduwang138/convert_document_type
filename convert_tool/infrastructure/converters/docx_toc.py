"""pdf → docx 之后的目录页修复。

pdf2docx 会把目录页里「条目 + 点线 + 页码」的多行合并成一个两端对齐
（JUSTIFY）段落，Word 打开时这些条目被横向拉开、页码掉行并粘住下一行文字。
这里把这类段落拆回逐条一行，改用「右对齐制表位 + 点前导符」，并沿用原段落的
缩进与行距，还原常见目录样式。

真实 PDF 里一条目录可能被切成多个 run（文字 / 点线 / 页码各一段），
因此按整段文本流解析，而不依赖 run 边界。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from .docx_layout import usable_width_pt
from .docx_session import commit_docx, load_docx

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查
    from docx.document import Document as DocumentObject

_ENTRY_PATTERN = re.compile(
    r"(?P<title>[^.\u2026\s][^.\u2026]{0,60}?)[ \t]*[.\u2026]{3,}[ \t]*(?P<page>\d{1,4})(?!\d)"
)
_CENTERED_TITLES = {"目录", "目 录", "contents", "table of contents"}
_MIN_COVERAGE = 0.6


def _entries_in(text: str) -> list[tuple[str, str]]:
    entries = []
    covered = 0
    for matched in _ENTRY_PATTERN.finditer(text):
        title = matched.group("title").strip()
        if not title:
            continue
        entries.append((title, matched.group("page")))
        covered += matched.end() - matched.start()
    if not entries or covered < _MIN_COVERAGE * len(text.strip()):
        return []  # 目录条目之间夹着正文，不按目录处理
    return entries


def _length_pt(length) -> float:
    return length.pt if length is not None else 0.0


def normalize_toc(docx_path: Path | DocumentObject) -> int:
    """修复 docx 中的目录段落，返回被重写的段落数。

    python-docx 缺失时静默返回 0，不影响正常转换结果。
    `docx_path` 可以是路径（独立调用，自己落盘），也可以是 FidelityChain 传来的
    已打开 Document（共享会话，由链统一落盘）。
    """
    try:
        from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT, WD_TAB_LEADER
        from docx.oxml import OxmlElement
        from docx.shared import Pt
        from docx.text.paragraph import Paragraph
    except ImportError:  # pragma: no cover - 可选依赖
        return 0

    document, owned = load_docx(docx_path)
    usable_pt = usable_width_pt(document)

    rewritten = 0
    for paragraph in list(document.paragraphs):
        entries = _entries_in(paragraph.text)
        if not entries:
            _center_title(paragraph, WD_ALIGN_PARAGRAPH)
            continue
        template = next((run for run in paragraph.runs if run.text.strip()), None)
        source_format = paragraph.paragraph_format
        tab_stop = Pt(
            max(
                usable_pt
                - _length_pt(source_format.left_indent)
                - _length_pt(source_format.right_indent),
                1.0,
            )
        )
        anchor = paragraph._p
        for order, (title, page) in enumerate(reversed(entries)):
            new_p = OxmlElement("w:p")
            anchor.addnext(new_p)
            item = Paragraph(new_p, paragraph._parent)
            item.style = paragraph.style
            item.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
            item.paragraph_format.left_indent = source_format.left_indent
            item.paragraph_format.right_indent = source_format.right_indent
            item.paragraph_format.first_line_indent = Pt(0)
            if source_format.line_spacing is not None:
                item.paragraph_format.line_spacing = source_format.line_spacing
            # 原段落的段前距只属于块首那一条，逐条复制会把目录拉成两倍行高。
            is_first = order == len(entries) - 1
            item.paragraph_format.space_before = source_format.space_before if is_first else Pt(0)
            item.paragraph_format.space_after = Pt(0)
            item.paragraph_format.tab_stops.add_tab_stop(
                tab_stop, WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS
            )
            run = item.add_run(title)
            if template is not None:
                run.font.size = template.font.size
                run.font.name = template.font.name
                run.font.bold = template.font.bold
            run.add_tab()
            run.add_text(page)
        anchor.getparent().remove(anchor)
        rewritten += 1

    if rewritten:
        commit_docx(document, docx_path, owned=owned)
    return rewritten


def _center_title(paragraph, alignment) -> None:
    """pdf2docx 会把目录标题设为右对齐，这里恢复为居中。"""
    if len(paragraph.runs) == 1 and paragraph.text.strip().lower() in _CENTERED_TITLES:
        paragraph.paragraph_format.alignment = alignment.CENTER
