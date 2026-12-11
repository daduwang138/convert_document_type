"""pdf → docx 之后的阅读顺序与图片位置修复。

pdf2docx 对两类版面会「排版跑」：
* 双栏：把同一 y 行的左右栏文字合并成一个段落，阅读顺序变成「左1右1左2右2」；
* 浮动图：把图片统一推到正文末尾，丢失图文环绕的相对位置。

这里只在**安全条件**下修复（纯文本双栏 / 单图 + 文本），有表格、多图等复杂
结构时跳过，避免误伤。修复依据来自源 PDF 的坐标与 `reading_order.order_blocks`。
"""

from __future__ import annotations

from pathlib import Path

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _pdf_lines(source: Path):
    """用阅读顺序模块取源 PDF 的有序文本行（仅第一页）。"""
    import pymupdf

    from .reading_order import order_blocks

    document = pymupdf.open(str(source))
    try:
        if not document:
            return []
        page = document[0]
        blocks = []
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                text = "".join(span["text"] for span in line["spans"]).strip()
                if text:
                    blocks.append({"bbox": line["bbox"], "text": text, "type": 0})
        return [str(item["text"]) for item in order_blocks(blocks)]
    finally:
        document.close()


def _pdf_image_overlap(source: Path) -> tuple[tuple[float, float, float, float], list[str]] | None:
    """取第一页唯一图片的矩形及与其垂直重叠的文本行。"""
    import pymupdf

    document = pymupdf.open(str(source))
    try:
        if not document:
            return None
        page = document[0]
        images = [
            tuple(image["bbox"]) for image in page.get_text("dict")["blocks"] if image["type"] == 1
        ]
        if len(images) != 1:
            return None
        rect = images[0]
        overlapping = [
            "".join(span["text"] for span in line["spans"]).strip()
            for block in page.get_text("dict")["blocks"]
            for line in block.get("lines", [])
            if line["spans"] and not (line["bbox"][3] < rect[1] or line["bbox"][1] > rect[3])
        ]
        overlapping = [text for text in overlapping if text]
        return rect, overlapping
    finally:
        document.close()


def restore_reading_order(docx_path: Path, source_pdf: Path) -> int:
    """按源 PDF 阅读顺序重排纯文本双栏 DOCX，返回重排段落数。

    仅在 DOCX 无表格、无图片且源 PDF 行序与当前段落序不同时生效。
    """
    try:
        from docx import Document
    except ImportError:  # pragma: no cover - 可选依赖
        return 0

    expected = _pdf_lines(source_pdf)
    if len(expected) < 4:
        return 0
    document = Document(str(docx_path))
    if document.tables or document.inline_shapes:
        return 0
    paragraphs = [paragraph for paragraph in document.paragraphs if paragraph.text.strip()]
    current = [paragraph.text.strip() for paragraph in paragraphs]
    if current == expected:
        return 0

    # 拆分合并段落：把每个 DOCX 段落拆解为若干个源 PDF 行（按出现顺序）。
    rebuilt: list[str] = []
    for text in current:
        pieces = [line for line in expected if line in text]
        if pieces:
            # 按在段落中的位置排序，避免长行包含短行时顺序错乱。
            pieces.sort(key=lambda line: text.index(line))
            remainder = text
            for piece in pieces:
                remainder = remainder.replace(piece, "", 1).strip()
            if remainder and remainder not in pieces:
                pieces.append(remainder)
            rebuilt.extend(pieces)
        else:
            rebuilt.append(text)
    if sorted(rebuilt) != sorted(expected):
        return 0  # 内容对不上，放弃重排以免丢字
    ordered = [line for line in expected if line in rebuilt]
    if len(ordered) != len(expected):
        return 0
    # 重写段落文本：复用原段落节点，逐段替换其 run。
    for paragraph in paragraphs:
        parent = paragraph._p.getparent()
        if parent is not None:
            parent.remove(paragraph._p)
    body = document.element.body
    for index, text in enumerate(ordered):
        if index < len(paragraphs):
            node = paragraphs[index]._p
            node.tail = None
            for run in node.findall(f"{_W}r"):
                node.remove(run)
            from docx.oxml import OxmlElement

            run = OxmlElement("w:r")
            t = OxmlElement("w:t")
            t.text = text
            run.append(t)
            node.append(run)
            body.insert(index, node)
        else:
            from docx.oxml import OxmlElement

            node = OxmlElement("w:p")
            run = OxmlElement("w:r")
            t = OxmlElement("w:t")
            t.text = text
            run.append(t)
            node.append(run)
            body.insert(index, node)
    document.save(str(docx_path))
    return len(ordered)


def restore_formulas(docx_path: Path) -> int:
    """把 PDF→DOCX 中疑似行间公式的纯文本段落原地转成可编辑 OMML。

    保守判定复用 `looks_like_formula`；失败时保留原文，不影响其他内容。
    """
    from convert_tool.infrastructure.analysis.formula import looks_like_formula, to_latex

    from .omml import latex_to_omml

    try:
        from docx import Document
    except ImportError:  # pragma: no cover - 可选依赖
        return 0

    document = Document(str(docx_path))
    converted = 0
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if not text or not looks_like_formula(text):
            continue
        try:
            omath = latex_to_omml(to_latex(text))
        except (ValueError, TypeError):
            continue
        element = paragraph._p
        for child in list(element):
            if child.tag != f"{_W}pPr":
                element.remove(child)
        element.append(omath)
        converted += 1
    if converted:
        document.save(str(docx_path))
    return converted


def restore_merged_columns(docx_path: Path) -> int:
    """把「合并单元格被展开」的重复列还原为 Word 的合并单元格，返回合并数。

    pdf2docx 不写 `gridSpan`：原 PDF 里横向合并的单元格（如电子发票的
    「名称：南京中兴新软件…」「价税合计（大写）」「项目名称 规格型号 …」行）
    会被展开成多个并列单元格，并**把同一份内容复制到每一列**——用户在 Word
    里看到的就是整行内容重复。

    判定：同一行内**相邻且内容完全相同**的非空单元格即是被展开的合并单元格。
    还原方式与 Word 原生一致——保留首列、删除其余列的 tc、给首列加
    `gridSpan`，而不是简单删列（删列会丢掉真实存在的多列结构）。
    """
    try:
        from docx import Document
    except ImportError:  # pragma: no cover - 可选依赖
        return 0

    document = Document(str(docx_path))
    merged = 0
    for table in document.tables:
        merged += _merge_expanded_cells(table)
    if merged:
        document.save(str(docx_path))
    return merged


def _merge_expanded_cells(table) -> int:
    """把每行内相邻且内容相同的单元格还原为合并单元格；返回合并数。

    必须操作底层的**物理** `w:tc` 列表：python-docx 的 `row.cells` 是逻辑视图，
    会按 `gridSpan` 把同一个 tc 展开成多个引用，据此删除会误删相邻单元格。
    """
    merged = 0
    for row in table.rows:
        cells = row._tr.findall(f"{_W}tc")
        if len(cells) < 2:
            continue
        index = 0
        while index < len(cells) - 1:
            text = _cell_text(cells[index])
            if not text:
                index += 1
                continue
            end = index + 1
            while end < len(cells) and _cell_text(cells[end]) == text:
                end += 1
            span = end - index
            if span > 1:
                _apply_horizontal_merge(cells, index, span)
                merged += 1
                # 合并后逻辑列数减少，继续从合并点右侧判断
                index = end
                continue
            index = end
    return merged


def _cell_text(cell) -> str:
    """取 tc 的全部文本（w:t 拼接）。"""
    parts = [node.text or "" for node in cell.iter(f"{_W}t")]
    return "".join(parts).strip()


def _apply_horizontal_merge(cells: list, start: int, span: int) -> bool:
    """把 cells[start] 与其后 span-1 个 tc 合并为一格（Word 的 gridSpan）。"""
    keep = cells[start]
    for cell in cells[start + 1 : start + span]:
        parent = cell.getparent()
        if parent is not None:
            parent.remove(cell)
    properties = keep.find(f"{_W}tcPr")
    if properties is None:
        properties = keep.makeelement(f"{_W}tcPr", {})
        keep.insert(0, properties)
    existing = properties.find(f"{_W}gridSpan")
    if existing is not None:
        properties.remove(existing)
    span_element = properties.makeelement(f"{_W}gridSpan", {f"{_W}val": str(span)})
    properties.append(span_element)
    return True


def restore_image_position(docx_path: Path, source_pdf: Path) -> int:
    """把单张浮动图移到与其垂直重叠的文字之后，返回移动次数。"""
    try:
        from docx import Document
    except ImportError:  # pragma: no cover - 可选依赖
        return 0

    overlap = _pdf_image_overlap(source_pdf)
    if overlap is None:
        return 0
    _, overlapping = overlap
    if not overlapping:
        return 0

    document = Document(str(docx_path))
    if len(document.inline_shapes) != 1:
        return 0
    paragraphs = list(document.paragraphs)
    image_paragraph = next(
        (paragraph for paragraph in paragraphs if paragraph._p.xpath(".//w:drawing")), None
    )
    if image_paragraph is None:
        return 0
    target = next(
        (paragraph for paragraph in paragraphs if paragraph.text.strip() in overlapping),
        None,
    )
    if target is None:
        return 0
    parent = image_paragraph._p.getparent()
    target_parent = target._p.getparent()
    if parent is None or target_parent is None or parent is not target_parent:
        return 0
    parent.remove(image_paragraph._p)
    target._p.addnext(image_paragraph._p)
    document.save(str(docx_path))
    return 1
