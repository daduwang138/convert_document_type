"""Word（.docx）→ PDF：优先 LibreOffice，未安装时用内置简约排版兜底。

内置渲染只保证「内容可读、可复制、可分页」：字体统一为 PyMuPDF 内置 CJK 字体，
支持标题层级、正文自动换行、段落对齐、粗体、列表项目符号/编号、内嵌图片与简单表格；
页眉页脚、分栏、精确行距与样式细节不还原——所以能力标签是「尽力还原」，有 LibreOffice 时走它。

写入用 `TextWriter` 而非 `insert_text`：后者在页宽处直接截断字符串（不换行），
长行会丢字；`TextWriter` 按实际字体度量布局，配合本模块的断行结果不会截断。
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Sequence
from io import BytesIO

from convert_tool.domain.exceptions import TaskCancelledError

from .contracts import ConversionContext
from .input_guard import load_docx_document

logger = logging.getLogger(__name__)

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_EMU_PER_PT = 12700.0

PAGE_WIDTH = 595.28  # A4
PAGE_HEIGHT = 841.89
MARGIN = 56.7  # 2cm
BODY_SIZE = 11.0
LINE_FACTOR = 1.5
TABLE_SIZE = 9.0
FONT_NAME = "china-ss"  # PyMuPDF 内置 Droid Sans Fallback，覆盖中英文
HEADING_SIZES = {
    "title": 22.0,
    "heading 1": 20.0,
    "heading 2": 17.0,
    "heading 3": 15.0,
    "heading 4": 13.0,
    "heading 5": 12.0,
    "heading 6": 12.0,
}


class DocxToPdfConverter:
    """docx → pdf。runner 可用时交给 LibreOffice，否则内置渲染。"""

    def __init__(self, runner) -> None:
        self._runner = runner

    def convert(self, context: ConversionContext) -> str | None:
        if getattr(self._runner, "available", False):
            self._runner.convert_to(
                source=context.source_path,
                target_path=context.target_path,
                target=context.key.target,
            )
            return None
        self._render(context)
        return None

    def _render(self, context: ConversionContext) -> None:
        import docx
        import pymupdf

        document = load_docx_document(context.source_path)
        font = pymupdf.Font(FONT_NAME)
        pdf = pymupdf.open()
        max_width = PAGE_WIDTH - 2 * MARGIN
        state: dict = {"writer": None, "render_mode": 0, "font": font}

        def flush() -> None:
            """把待写入的文本落到当前页；按块刷新可保住正文的阅读顺序。"""
            writer = state.get("writer")
            if writer is None:
                return
            writer.write_text(state["page"], color=(0, 0, 0), render_mode=state["render_mode"])
            state["writer"] = None

        def open_page() -> None:
            state["page"] = pdf.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
            state["y"] = MARGIN

        def ensure_space(height: float) -> None:
            if state["y"] + height <= PAGE_HEIGHT - MARGIN:
                return
            flush()
            open_page()

        def write(x: float, y: float, text: str, size: float, bold: bool) -> None:
            # 2 = 填充 + 描边，用于模拟粗体；3 是「不可见」模式，不能用。
            mode = 2 if bold else 0
            if state["writer"] is None:
                state["writer"] = pymupdf.TextWriter(state["page"].rect)
                state["render_mode"] = mode
            elif state["render_mode"] != mode:
                flush()
                state["writer"] = pymupdf.TextWriter(state["page"].rect)
                state["render_mode"] = mode
            state["writer"].append((x, y), text, font=font, fontsize=size)

        def check_abort() -> None:
            if context.should_abort is not None and context.should_abort():
                raise TaskCancelledError("转换已被取消")

        state["page"] = pdf.new_page(width=PAGE_WIDTH, height=PAGE_HEIGHT)
        state["y"] = MARGIN
        try:
            headers, footers = _chrome_lines(document)
            for line in headers:
                _draw_plain_text(line, state, ensure_space, write, max_width, size=9.0)
            for block in document.iter_inner_content():
                check_abort()
                if isinstance(block, docx.table.Table):
                    _draw_table(block, state, ensure_space, write)
                else:
                    if _page_break_before(block) and state["y"] > MARGIN:
                        flush()
                        open_page()
                    _draw_paragraph(block, state, ensure_space, write, max_width)
                    for text in _textbox_lines(block._p):
                        _draw_plain_text(text, state, ensure_space, write, max_width)
                    _draw_paragraph_images(block, state, ensure_space, flush, max_width)
                    if _has_page_break(block):
                        flush()
                        open_page()
                flush()
            for line in footers:
                _draw_plain_text(line, state, ensure_space, write, max_width, size=9.0)
            flush()
            # 内置 CJK 字体完整嵌入约 1.6 MB；子集化后只剩实际用到的字形。
            pdf.subset_fonts()
            pdf.save(str(context.target_path), garbage=4, deflate=True)
        finally:
            pdf.close()


def _page_break_before(paragraph) -> bool:
    properties = paragraph._p.find(f"{_W}pPr")
    if properties is None:
        return False
    node = properties.find(f"{_W}pageBreakBefore")
    if node is None:
        return False
    value = node.get(f"{_W}val")
    return value is None or value.lower() not in ("0", "false", "off")


def _has_page_break(paragraph) -> bool:
    """仅检查段落直接 run 中的分页符，避免把文本框/图形内的分页符当成正文分页。"""
    for container in paragraph._p:
        if container.tag not in (f"{_W}r", f"{_W}hyperlink"):
            continue
        for br in container.iter(f"{_W}br"):
            if br.get(f"{_W}type") == "page":
                return True
    return False


def _line_height(size: float) -> float:
    return size * LINE_FACTOR


def _xml_text(element) -> str:
    """拼接元素内的 w:t 文本（跳过 mc:Fallback，避免同一文本框/图形重复）。"""
    parts: list[str] = []

    def walk(node) -> None:
        if node.tag == f"{_MC}Fallback":
            return
        if node.tag == f"{_W}t":
            parts.append(node.text or "")
            return
        if node.tag == f"{_W}tab":
            parts.append(" ")
            return
        for child in node:
            walk(child)

    walk(element)
    return "".join(parts)


def _textbox_lines(element) -> list[str]:
    """提取 DrawingML/VML 文本框内的段落文字；跳过 mc:Fallback 避免同一文本框重复。"""
    lines: list[str] = []

    def walk(node) -> None:
        for child in node:
            if child.tag == f"{_MC}Fallback":
                continue
            if child.tag == f"{_W}txbxContent":
                for paragraph in child.iter(f"{_W}p"):
                    text = _xml_text(paragraph)
                    if text.strip():
                        lines.append(text.strip())
                continue
            walk(child)

    walk(element)
    return lines


def _cell_parts(cell_element) -> list[str]:
    """递归读取单元格文字（含嵌套表格与文本框），按文档顺序返回段落列表。"""
    parts: list[str] = []

    def walk(node) -> None:
        for child in node:
            tag = child.tag
            if tag == f"{_W}p":
                text = _xml_text(child)
                if text.strip():
                    parts.append(text.strip())
            elif tag == f"{_W}tbl":
                for row in child.findall(f"{_W}tr"):
                    for cell in row.findall(f"{_W}tc"):
                        walk(cell)
            elif tag in (
                f"{_W}sdt",
                f"{_W}sdtContent",
                f"{_W}customXml",
                f"{_W}ins",
                f"{_W}smartTag",
            ):
                walk(child)

    walk(cell_element)
    return parts


def _part_lines(part) -> list[str]:
    lines = [paragraph.text.strip() for paragraph in part.paragraphs if paragraph.text.strip()]
    lines.extend(_textbox_lines(part._element))
    for table in part.tables:
        for row in table.rows:
            for cell in row.cells:
                text = cell.text.strip()
                if text:
                    lines.append(text)
    return lines


def _chrome_lines(document) -> tuple[list[str], list[str]]:
    """页眉/页脚文字（含文本框），按首次出现顺序去重。"""
    headers: list[str] = []
    footers: list[str] = []
    seen_headers: set[str] = set()
    seen_footers: set[str] = set()
    for section in document.sections:
        for part, bucket, seen in (
            (section.header, headers, seen_headers),
            (section.footer, footers, seen_footers),
        ):
            try:
                lines = _part_lines(part)
            except (AttributeError, KeyError, ValueError):
                continue
            for line in lines:
                if line not in seen:
                    seen.add(line)
                    bucket.append(line)
    return headers, footers


def _draw_plain_text(
    text: str,
    state,
    ensure_space,
    write,
    max_width: float,
    *,
    size: float = BODY_SIZE,
) -> None:
    font = state["font"]
    height = _line_height(size)
    for line in _wrap(text, font, size, max_width):
        ensure_space(height)
        write(MARGIN, state["y"] + size, line, size, False)
        state["y"] += height


def _tokens(text: str) -> list[str]:
    """把文本切成断行单位：英文/数字连写成一个词，中文与标点各自成词。"""
    tokens: list[str] = []
    buffer = ""
    for char in text:
        if char.isascii() and not char.isspace():
            buffer += char
            continue
        if buffer:
            tokens.append(buffer)
            buffer = ""
        tokens.append(char)
    if buffer:
        tokens.append(buffer)
    return tokens


def _wrap(text: str, font, size: float, max_width: float) -> list[str]:
    """按宽度断行：优先整词换行，超长英文串才按字符硬切。"""
    if not text:
        return [""]
    lines: list[str] = []
    current = ""
    for token in _tokens(text):
        if not current and token.isspace():
            continue
        candidate = current + token
        if font.text_length(candidate, size) <= max_width:
            current = candidate
            continue
        if current:
            lines.append(current.rstrip())
            current = ""
            if token.isspace():
                continue
        if font.text_length(token, size) <= max_width:
            current = token
            continue
        for char in token:
            if font.text_length(current + char, size) <= max_width:
                current += char
            else:
                lines.append(current)
                current = char
    if current.strip():
        lines.append(current.rstrip())
    return lines or [""]


def _paragraph_style(paragraph) -> tuple[float, bool]:
    name = (paragraph.style.name or "").strip().lower() if paragraph.style is not None else ""
    size = HEADING_SIZES.get(name, BODY_SIZE)
    bold = name in HEADING_SIZES
    for run in paragraph.runs:
        if run.font is not None and run.font.size is not None:
            size = float(run.font.size.pt)
            break
    if any(run.bold for run in paragraph.runs):
        bold = True
    return size, bold


def _paragraph_images(paragraph) -> list[tuple[bytes, float, float]]:
    """读取段落内的 DrawingML 图片（inline 与 anchor），返回 (位流, 宽pt, 高pt)。"""
    images: list[tuple[bytes, float, float]] = []
    for container in paragraph._p.iter(f"{_WP}inline", f"{_WP}anchor"):
        blip = next(container.iter(f"{_A}blip"), None)
        if blip is None:
            continue
        relationship_id = blip.get(f"{_R}embed")
        if not relationship_id:
            continue
        try:
            part = paragraph.part.related_parts[relationship_id]
            blob = part.blob
        except (KeyError, AttributeError):
            continue
        if not blob:
            continue
        width_pt = height_pt = 0.0
        extent = container.find(f"{_WP}extent")
        if extent is not None:
            try:
                width_pt = float(extent.get("cx", "0")) / _EMU_PER_PT
                height_pt = float(extent.get("cy", "0")) / _EMU_PER_PT
            except (TypeError, ValueError):
                width_pt = height_pt = 0.0
        if width_pt <= 0 or height_pt <= 0:
            try:
                from PIL import Image

                with Image.open(BytesIO(blob)) as image:
                    width_pt, height_pt = image.size[0] * 0.75, image.size[1] * 0.75
            except Exception:
                logger.debug("DOCX 图片尺寸读取失败，跳过图片", exc_info=True)
                continue
        images.append((blob, width_pt, height_pt))
    return images


def _draw_paragraph_images(paragraph, state, ensure_space, flush, max_width: float) -> None:
    """把段落内图片按版心宽度等比缩放后插入当前页。"""
    import pymupdf

    for blob, width_pt, height_pt in _paragraph_images(paragraph):
        if width_pt > max_width:
            ratio = max_width / width_pt
            width_pt *= ratio
            height_pt *= ratio
        ensure_space(height_pt + 4)
        flush()
        rect = pymupdf.Rect(MARGIN, state["y"], MARGIN + width_pt, state["y"] + height_pt)
        try:
            state["page"].insert_image(rect, stream=blob, keep_proportion=True)
        except Exception:
            logger.debug("DOCX 图片写入 PDF 失败，跳过", exc_info=True)
            continue
        state["y"] += height_pt + 4


def _draw_paragraph(paragraph, state, ensure_space, write, max_width: float) -> None:
    font = state["font"]
    size, bold = _paragraph_style(paragraph)
    text = paragraph.text.strip()
    height = _line_height(size)
    if not text:
        ensure_space(height)
        state["y"] += height * 0.6
        return

    style_name = (paragraph.style.name or "").strip().lower() if paragraph.style is not None else ""
    if "list bullet" in style_name:
        text = f"• {text}"
        state["list_number"] = 0
    elif "list number" in style_name:
        state["list_number"] = int(state.get("list_number", 0)) + 1
        text = f"{state['list_number']}. {text}"
    else:
        state["list_number"] = 0

    alignment = getattr(paragraph, "alignment", None)
    align = getattr(alignment, "value", alignment)
    for line in _wrap(text, font, size, max_width):
        ensure_space(height)
        length = font.text_length(line, size)
        if align == 1:  # center
            x = (PAGE_WIDTH - length) / 2
        elif align == 2:  # right
            x = PAGE_WIDTH - MARGIN - length
        else:
            x = MARGIN
        write(x, state["y"] + size, line, size, bold)
        state["y"] += height


def _grid_span(cell_element) -> int:
    """读取 `w:gridSpan`，返回该单元格跨越的列数（默认 1）。"""
    properties = cell_element.find(f"{_W}tcPr")
    if properties is None:
        return 1
    span = properties.find(f"{_W}gridSpan")
    if span is None:
        return 1
    try:
        return max(1, int(span.get(f"{_W}val", "1")))
    except (TypeError, ValueError):  # pragma: no cover - 防御
        return 1


def _table_font_size(table) -> float:
    """取表格内最常用的字号（半磅值），缺省回退 TABLE_SIZE；限制在 7–14 pt。"""
    sizes: Counter[float] = Counter()
    for node in table._tbl.iter(f"{_W}sz"):
        raw = node.get(f"{_W}val")
        if not raw:
            continue
        try:
            value = int(raw) / 2.0
        except ValueError:
            continue
        if 6.0 <= value <= 20.0:
            sizes[value] += 1
    if not sizes:
        return TABLE_SIZE
    return max(7.0, min(14.0, sizes.most_common(1)[0][0]))


def _draw_table(table, state, ensure_space, write) -> None:
    import pymupdf

    font = state["font"]

    rows = list(table.rows)
    if not rows:
        return
    # 必须按物理 `w:tc` 取单元格：python-docx 的 `row.cells` 会按 gridSpan
    # 把合并单元格展开成多个引用，逐格绘制会让合并内容重复出现。
    row_specs: list[list[tuple[str, int]]] = []
    columns = 0
    for row in rows:
        specs: list[tuple[str, int]] = []
        for cell_element in row._tr.findall(f"{_W}tc"):
            text = " ".join(_cell_parts(cell_element)).strip()
            specs.append((text, _grid_span(cell_element)))
        row_specs.append(specs)
        columns = max(columns, sum(span for _, span in specs))
    if columns == 0:
        return
    max_width = PAGE_WIDTH - 2 * MARGIN
    column_width = max_width / columns
    table_size = _table_font_size(table)
    line_height = _line_height(table_size)
    state["y"] += 3  # 表格与上下段落之间留一点呼吸空间

    for specs in row_specs:
        wrapped = [_wrap(text, font, table_size, column_width * span - 7) for text, span in specs]
        row_height = max(len(lines) for lines in wrapped) * line_height + 6
        ensure_space(row_height)
        y = state["y"]
        column = 0
        for (_text, span), lines in zip(specs, wrapped, strict=True):
            x = MARGIN + column * column_width
            width = column_width * span
            state["page"].draw_rect(
                pymupdf.Rect(x, y, x + width, y + row_height),
                color=(0.62, 0.62, 0.62),
                width=0.5,
            )
            for offset, line in enumerate(lines):
                if not line:
                    continue
                write(x + 3.5, y + table_size + offset * line_height, line, table_size, False)
            column += span
        state["y"] = y + row_height
    state["y"] += 5


__all__: Sequence[str] = ("DocxToPdfConverter",)
