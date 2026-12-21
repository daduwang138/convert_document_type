from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from ..analysis.formula import looks_like_formula, to_latex
from .contracts import ConversionContext
from .input_guard import load_docx_document
from .markdown_ast import Block, Inline, parse_inline, parse_markdown
from .omml import add_formula_paragraph, latex_to_omml_inline

logger = logging.getLogger(__name__)


def xml_compatible(text: str) -> str:
    """移除 XML 1.0 不允许的控制字符（写 xlsx / docx 前统一净化）。"""
    return "".join(
        char
        for char in text
        if char in "\t\n\r"
        or 0x20 <= ord(char) <= 0xD7FF
        or 0xE000 <= ord(char) <= 0xFFFD
        or 0x10000 <= ord(char) <= 0x10FFFF
    )


def _chrome_lines(document) -> tuple[list[str], list[str]]:
    """页眉/页脚文字：纯文本导出时不能整段丢掉（只有页眉的文档会变成空文件）。"""
    headers: list[str] = []
    footers: list[str] = []
    seen: set[str] = set()
    for section in document.sections:
        for part, bucket in ((section.header, headers), (section.footer, footers)):
            lines = [paragraph.text.strip() for paragraph in part.paragraphs]
            for table in part.tables:
                for row in table.rows:
                    lines.append("\t".join(cell.text.strip() for cell in row.cells))
            for line in lines:
                if line and line not in seen:
                    seen.add(line)
                    bucket.append(line)
    return headers, footers


class DocxToTextConverter:
    def convert(self, context: ConversionContext) -> None:
        document = load_docx_document(context.source_path)
        headers, footers = _chrome_lines(document)
        lines = [*headers, *(paragraph.text for paragraph in document.paragraphs)]
        for table in document.tables:
            for row in table.rows:
                lines.append("\t".join(cell.text for cell in row.cells))
        lines.extend(footers)
        context.target_path.write_text("\n".join(lines), encoding="utf-8")


def _add_hyperlink(paragraph: Any, text: str, href: str) -> None:
    """写入可点击的外部超链接；仅允许安全协议，其余按纯文本输出。"""
    if not href.startswith(("http://", "https://", "mailto:")):
        paragraph.add_run(text)
        return
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    r_id = paragraph.part.relate_to(href, RT.HYPERLINK, is_external=True)
    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("r:id"), r_id)
    run = OxmlElement("w:r")
    properties = OxmlElement("w:rPr")
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "0563C1")
    properties.append(color)
    underline = OxmlElement("w:u")
    underline.set(qn("w:val"), "single")
    properties.append(underline)
    run.append(properties)
    text_node = OxmlElement("w:t")
    text_node.set(qn("xml:space"), "preserve")
    text_node.text = text
    run.append(text_node)
    hyperlink.append(run)
    paragraph._p.append(hyperlink)


def _append_inline_math(paragraph: Any, latex: str) -> None:
    """行内公式写成 Word 原生 oMath（可继续编辑）。"""
    paragraph._p.append(latex_to_omml_inline(latex))


def _add_image(paragraph: Any, part: Inline, base_dir: Path | None) -> None:
    """嵌入本地相对图片（限制在版心宽度内）；远程/缺失/非图片降级为 alt 文本。"""
    alt = xml_compatible(part.text)
    href = part.href.strip()
    if base_dir is None or href.startswith(("http://", "https://", "data:")):
        if alt:
            paragraph.add_run(alt)
        return
    from urllib.parse import unquote

    candidate = Path(unquote(href))
    if not candidate.is_absolute():
        candidate = base_dir / candidate
    if not candidate.is_file():
        if alt:
            paragraph.add_run(alt)
        return
    try:
        from docx.shared import Inches
        from PIL import Image

        with Image.open(candidate) as image:
            width_px, _ = image.size
        width_inches = min(max(width_px / 96.0, 0.5), 6.0)
        run = paragraph.add_run()
        run.add_picture(str(candidate), width=Inches(width_inches))
    except Exception:
        logger.debug("Markdown 图片嵌入失败，降级为 alt 文本: %s", candidate, exc_info=True)
        if alt:
            paragraph.add_run(alt)


def _add_inline(paragraph: Any, spans: list[Inline], base_dir: Path | None = None) -> None:
    """把行内 Markdown 样式写成 Word run（加粗/斜体/删除线/代码/链接/图片/换行/行内公式）。"""
    for part in spans:
        if not part.text and part.kind not in ("math", "image", "br"):
            continue
        text = xml_compatible(part.text)
        if part.kind == "strong":
            paragraph.add_run(text).bold = True
        elif part.kind == "em":
            paragraph.add_run(text).italic = True
        elif part.kind == "strike":
            paragraph.add_run(text).font.strike = True
        elif part.kind == "br":
            paragraph.add_run().add_break()
        elif part.kind == "code":
            run = paragraph.add_run(text)
            run.font.name = "Consolas"
        elif part.kind == "link":
            _add_hyperlink(paragraph, text, part.href)
        elif part.kind == "image":
            _add_image(paragraph, part, base_dir)
        elif part.kind == "math":
            _append_inline_math(paragraph, part.text)
        else:
            paragraph.add_run(text)


def _set_paragraph_shading(paragraph: Any, fill: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    properties = paragraph._p.get_or_add_pPr()
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), fill)
    properties.append(shading)


def _set_cell_shading(cell: Any, fill: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    properties = cell._tc.get_or_add_tcPr()
    shading = OxmlElement("w:shd")
    shading.set(qn("w:val"), "clear")
    shading.set(qn("w:color"), "auto")
    shading.set(qn("w:fill"), fill)
    properties.append(shading)


def _add_bottom_border(paragraph: Any) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    properties = paragraph._p.get_or_add_pPr()
    borders = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "6")
    bottom.set(qn("w:space"), "1")
    bottom.set(qn("w:color"), "999999")
    borders.append(bottom)
    properties.append(borders)


def _paragraph_alignment(align: str) -> Any:
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    return {
        "center": WD_ALIGN_PARAGRAPH.CENTER,
        "right": WD_ALIGN_PARAGRAPH.RIGHT,
    }.get(align, WD_ALIGN_PARAGRAPH.LEFT)


def _add_code_block(document: Any, block: Block) -> None:
    from docx.shared import Pt

    paragraph = document.add_paragraph()
    _set_paragraph_shading(paragraph, "F6F8FA")
    run = paragraph.add_run(xml_compatible(block.text))
    run.font.name = "Consolas"
    run.font.size = Pt(9)


def _add_rule(document: Any) -> None:
    paragraph = document.add_paragraph()
    _add_bottom_border(paragraph)


def _add_quote(document: Any, block: Block, base_dir: Path | None = None) -> None:
    try:
        paragraph = document.add_paragraph(style="Quote")
    except KeyError:
        paragraph = document.add_paragraph()
    _add_inline(paragraph, parse_inline(block.text), base_dir)


def _add_table(document: Any, block: Block, base_dir: Path | None = None) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    columns = max(1, len(block.header))
    table = document.add_table(rows=1 + len(block.rows), cols=columns)
    table.style = "Table Grid"
    aligns = (block.aligns + ["left"] * columns)[:columns]

    def fill(cell: Any, value: str, align: str, *, bold: bool) -> None:
        paragraph = cell.paragraphs[0]
        paragraph.alignment = _paragraph_alignment(align)
        _add_inline(paragraph, parse_inline(value), base_dir)
        if bold:
            for run in paragraph.runs:
                run.bold = True

    for index in range(columns):
        cell = table.rows[0].cells[index]
        header = block.header[index] if index < len(block.header) else ""
        fill(cell, header, aligns[index], bold=True)
        _set_cell_shading(cell, "F2F2F2")
    header_row_properties = table.rows[0]._tr.get_or_add_trPr()
    repeat_header = OxmlElement("w:tblHeader")
    repeat_header.set(qn("w:val"), "true")
    header_row_properties.append(repeat_header)

    for row_index, row in enumerate(block.rows, start=1):
        for column_index in range(columns):
            value = row[column_index] if column_index < len(row) else ""
            fill(table.rows[row_index].cells[column_index], value, aligns[column_index], bold=False)


def _render_block(document: Any, block: Block, base_dir: Path | None = None) -> None:
    if block.kind == "heading":
        paragraph = document.add_heading(level=min(max(block.level, 1), 6))
        _add_inline(
            paragraph, block.inlines[0] if block.inlines else [Inline("text", block.text)], base_dir
        )
    elif block.kind == "paragraph":
        paragraph = document.add_paragraph()
        _add_inline(
            paragraph, block.inlines[0] if block.inlines else [Inline("text", block.text)], base_dir
        )
    elif block.kind == "list":
        from docx.shared import Pt

        for index, item in enumerate(block.inlines):
            ordered = (
                block.list_ordered[index] if index < len(block.list_ordered) else block.ordered
            )
            depth = block.list_depths[index] if index < len(block.list_depths) else 0
            task = block.list_tasks[index] if index < len(block.list_tasks) else ""
            style = "List Number" if ordered else "List Bullet"
            paragraph = document.add_paragraph(style=style)
            if depth > 0:
                paragraph.paragraph_format.left_indent = Pt(18 * (depth + 1))
            if task:
                paragraph.add_run("☑ " if task == "checked" else "☐ ")
            _add_inline(paragraph, item, base_dir)
    elif block.kind == "code":
        _add_code_block(document, block)
    elif block.kind == "quote":
        _add_quote(document, block, base_dir)
    elif block.kind == "rule":
        _add_rule(document)
    elif block.kind == "table":
        _add_table(document, block, base_dir)
    elif block.kind == "math":
        add_formula_paragraph(document, block.text)


def _segments(lines: list[str]) -> list[list[str] | str]:
    """按独立公式行切分 Markdown：围栏代码块内不做公式识别。"""
    segments: list[list[str] | str] = []
    buffer: list[str] = []
    in_fence = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            buffer.append(line)
            continue
        if not in_fence and stripped and not stripped.startswith("|") and looks_like_formula(line):
            if buffer:
                segments.append(buffer)
                buffer = []
            segments.append(line)
            continue
        buffer.append(line)
    if buffer:
        segments.append(buffer)
    return segments


class TextToDocxConverter:
    def convert(self, context: ConversionContext) -> None:
        from docx import Document as DocxDocument

        content = context.source_path.read_text(encoding="utf-8", errors="replace")
        markdown = context.key.source.value == "md"
        document = DocxDocument()
        if not markdown:
            for line in content.splitlines():
                context.abort_if_requested()
                if looks_like_formula(line):
                    add_formula_paragraph(document, to_latex(xml_compatible(line)))
                else:
                    document.add_paragraph(xml_compatible(line))
        else:
            for segment in _segments(content.splitlines()):
                context.abort_if_requested()
                if isinstance(segment, str):
                    add_formula_paragraph(document, to_latex(xml_compatible(segment)))
                    continue
                for block in parse_markdown("\n".join(segment)):
                    context.abort_if_requested()
                    _render_block(document, block, context.source_path.parent)
        document.save(str(context.target_path))
