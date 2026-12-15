"""Word（.docx）→ PDF：优先 LibreOffice，未安装时用内置简约排版兜底。

内置渲染只保证「内容可读、可复制、可分页」：字体统一为 PyMuPDF 内置 CJK 字体，
支持标题层级、正文自动换行、段落对齐、粗体、简单表格；图片、页眉页脚、分栏、
精确行距与样式细节不还原——所以能力标签是「尽力还原」，有 LibreOffice 时走它。

写入用 `TextWriter` 而非 `insert_text`：后者在页宽处直接截断字符串（不换行），
长行会丢字；`TextWriter` 按实际字体度量布局，配合本模块的断行结果不会截断。
"""

from __future__ import annotations

from collections.abc import Sequence

from convert_tool.domain.exceptions import TaskCancelledError

from .contracts import ConversionContext
from .input_guard import load_docx_document

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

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
            for block in document.iter_inner_content():
                check_abort()
                if isinstance(block, docx.table.Table):
                    _draw_table(block, state, ensure_space, write)
                else:
                    _draw_paragraph(block, state, ensure_space, write, max_width)
                flush()
            flush()
            # 内置 CJK 字体完整嵌入约 1.6 MB；子集化后只剩实际用到的字形。
            pdf.subset_fonts()
            pdf.save(str(context.target_path), garbage=4, deflate=True)
        finally:
            pdf.close()


def _line_height(size: float) -> float:
    return size * LINE_FACTOR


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


def _draw_paragraph(paragraph, state, ensure_space, write, max_width: float) -> None:
    font = state["font"]
    size, bold = _paragraph_style(paragraph)
    text = paragraph.text.strip()
    height = _line_height(size)
    if not text:
        ensure_space(height)
        state["y"] += height * 0.6
        return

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


def _draw_table(table, state, ensure_space, write) -> None:
    import pymupdf
    from docx.table import _Cell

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
            cell = _Cell(cell_element, table)
            text = " ".join(paragraph.text for paragraph in cell.paragraphs).strip()
            specs.append((text, _grid_span(cell_element)))
        row_specs.append(specs)
        columns = max(columns, sum(span for _, span in specs))
    if columns == 0:
        return
    max_width = PAGE_WIDTH - 2 * MARGIN
    column_width = max_width / columns
    line_height = _line_height(TABLE_SIZE)
    state["y"] += 3  # 表格与上下段落之间留一点呼吸空间

    for specs in row_specs:
        wrapped = [_wrap(text, font, TABLE_SIZE, column_width * span - 7) for text, span in specs]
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
                write(x + 3.5, y + TABLE_SIZE + offset * line_height, line, TABLE_SIZE, False)
            column += span
        state["y"] = y + row_height
    state["y"] += 5


__all__: Sequence[str] = ("DocxToPdfConverter",)
