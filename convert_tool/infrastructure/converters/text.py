from __future__ import annotations

import re

from ..analysis.formula import looks_like_formula, to_latex
from .contracts import ConversionContext
from .omml import add_formula_paragraph

# 与 markup.py 的 Markdown 子集保持一致，避免两处解析口径漂移。
_MD_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")
_MD_BULLET = re.compile(r"^\s*[-*+]\s+(.*)$")
_MD_ORDERED = re.compile(r"^\s*\d+[.)]\s+(.*)$")
# 行内样式：加粗、斜体、行内代码；按出现顺序切分，保留纯文本部分。
_MD_INLINE = re.compile(r"(\*\*[^*]+\*\*|(?<!\*)\*[^*]+\*(?!\*)|`[^`]+`)")


def _xml_compatible(text: str) -> str:
    return "".join(
        char
        for char in text
        if char in "\t\n\r"
        or 0x20 <= ord(char) <= 0xD7FF
        or 0xE000 <= ord(char) <= 0xFFFD
        or 0x10000 <= ord(char) <= 0x10FFFF
    )


class DocxToTextConverter:
    def convert(self, context: ConversionContext) -> None:
        from docx import Document as DocxDocument

        document = DocxDocument(str(context.source_path))
        lines = [paragraph.text for paragraph in document.paragraphs]
        for table in document.tables:
            for row in table.rows:
                lines.append("\t".join(cell.text for cell in row.cells))
        context.target_path.write_text("\n".join(lines), encoding="utf-8")


def _add_inline(paragraph, text: str) -> None:
    """把行内 Markdown 样式写成 Word run，无样式时整段写一个 run。"""
    for part in _MD_INLINE.split(text):
        if not part:
            continue
        if part.startswith("**") and part.endswith("**"):
            paragraph.add_run(_xml_compatible(part[2:-2])).bold = True
        elif part.startswith("`") and part.endswith("`"):
            run = paragraph.add_run(_xml_compatible(part[1:-1]))
            run.font.name = "Consolas"
        elif part.startswith("*") and part.endswith("*"):
            paragraph.add_run(_xml_compatible(part[1:-1])).italic = True
        else:
            paragraph.add_run(_xml_compatible(part))


class TextToDocxConverter:
    def convert(self, context: ConversionContext) -> None:
        from docx import Document as DocxDocument

        content = context.source_path.read_text(encoding="utf-8", errors="replace")
        markdown = context.key.source.value == "md"
        document = DocxDocument()
        for line in content.splitlines():
            context.abort_if_requested()
            # 公式优先：即使 Markdown 标题里含公式也不拆样式，交给 OMML 链。
            if looks_like_formula(line):
                add_formula_paragraph(document, to_latex(_xml_compatible(line)))
                continue
            if not markdown:
                document.add_paragraph(_xml_compatible(line))
                continue

            heading = _MD_HEADING.match(line)
            if heading:
                level = min(len(heading.group(1)), 6)
                paragraph = document.add_heading(level=level)
                _add_inline(paragraph, heading.group(2))
                continue
            bullet = _MD_BULLET.match(line)
            if bullet:
                paragraph = document.add_paragraph(style="List Bullet")
                _add_inline(paragraph, bullet.group(1))
                continue
            ordered = _MD_ORDERED.match(line)
            if ordered:
                paragraph = document.add_paragraph(style="List Number")
                _add_inline(paragraph, ordered.group(1))
                continue
            paragraph = document.add_paragraph()
            _add_inline(paragraph, line)
        document.save(str(context.target_path))
