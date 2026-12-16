"""pdf → docx 之后的阅读顺序与图片位置修复。

pdf2docx 对两类版面会「排版跑」：
* 双栏：把同一 y 行的左右栏文字合并成一个段落，阅读顺序变成「左1右1左2右2」；
* 浮动图：把图片统一推到正文末尾，丢失图文环绕的相对位置。

这里只在**安全条件**下修复（纯文本双栏 / 单图 + 文本），有表格、多图等复杂
结构时跳过，避免误伤。修复依据来自源 PDF 的坐标与 `reading_order.order_blocks`。
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from .docx_session import commit_docx, load_docx
from .xml_text import xml_safe

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查
    from docx.document import Document as DocumentObject

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

# 标题拆分判定：必须相对本段正文字号，否则「大字号公文」会把正文全拆成居中标题。
_TITLE_MIN_PT = 12.0
_TITLE_RATIO = 1.5
_TITLE_MAX_CHARS = 40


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


def restore_reading_order(docx_path: Path | DocumentObject, source_pdf: Path) -> int:
    """按源 PDF 阅读顺序重排纯文本双栏 DOCX，返回重排段落数。

    仅在 DOCX 无表格、无图片且源 PDF 行序与当前段落序不同时生效。
    `docx_path` 可以是路径，也可以是 FidelityChain 共享的已打开 Document。
    """
    try:
        import docx  # noqa: F401 - 确认依赖存在
    except ImportError:  # pragma: no cover - 可选依赖
        return 0

    expected = _pdf_lines(source_pdf)
    if len(expected) < 4:
        return 0
    document, owned = load_docx(docx_path)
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
            t.text = xml_safe(text)
            run.append(t)
            node.append(run)
            body.insert(index, node)
        else:
            from docx.oxml import OxmlElement

            node = OxmlElement("w:p")
            run = OxmlElement("w:r")
            t = OxmlElement("w:t")
            t.text = xml_safe(text)
            run.append(t)
            node.append(run)
            body.insert(index, node)
    commit_docx(document, docx_path, owned=owned)
    return len(ordered)


def _all_document_paragraphs(document: DocumentObject):
    """遍历正文和所有表格单元格内的段落（含嵌套表格）。"""
    from docx.text.paragraph import Paragraph

    for element in document.element.body.iter(f"{_W}p"):
        yield Paragraph(element, document)


def restore_formulas(docx_path: Path | DocumentObject) -> int:
    """把 PDF→DOCX 中疑似行间公式的纯文本段落原地转成可编辑 OMML。

    保守判定复用 `looks_like_formula`；失败时保留原文，不影响其他内容。
    表格单元格中的公式同样处理，不能只遍历 ``document.paragraphs``。
    """
    from convert_tool.infrastructure.analysis.formula import looks_like_formula, to_latex

    from .omml import latex_to_omml

    try:
        import docx  # noqa: F401 - 确认依赖存在
    except ImportError:  # pragma: no cover - 可选依赖
        return 0

    document, owned = load_docx(docx_path)
    converted = 0
    for paragraph in _all_document_paragraphs(document):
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
        commit_docx(document, docx_path, owned=owned)
    return converted


def restore_merged_columns(docx_path: Path | DocumentObject) -> int:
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
        import docx  # noqa: F401 - 确认依赖存在
    except ImportError:  # pragma: no cover - 可选依赖
        return 0

    document, owned = load_docx(docx_path)
    merged = 0
    for table in document.tables:
        merged += _merge_expanded_cells(table)
    if merged:
        commit_docx(document, docx_path, owned=owned)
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


def restore_image_position(docx_path: Path | DocumentObject, source_pdf: Path) -> int:
    """把浮动图移到正确位置，返回移动次数。

    单图：移到与其垂直重叠的文字之后。
    多图：pdf2docx 会把图片堆到段首，表格被推到图片之后。按 PDF 图片的 y 坐标
    把图片段落集中到第一个含文字的段落之后、第一个表格之前——还原「图片在页面上方、
    表格在下方」的版面（电子发票即此结构：二维码/监制章在顶部，表格在下方）。
    """
    try:
        import docx  # noqa: F401 - 确认依赖存在
    except ImportError:  # pragma: no cover - 可选依赖
        return 0

    document, owned = load_docx(docx_path)
    body = document.element.body
    # 用 xpath 统计含 drawing 的段落（比 inline_shapes 更全面，涵盖浮动图）。
    image_paragraphs = [
        elem for elem in body if elem.tag == f"{_W}p" and elem.xpath(".//w:drawing")
    ]
    shape_count = len(image_paragraphs)
    if shape_count == 0:
        return 0
    if shape_count == 1:
        moved = _restore_single_image(document, source_pdf)
    else:
        moved = _restore_multi_image(document, source_pdf)
    if moved:
        commit_docx(document, docx_path, owned=owned)
    return moved


def _restore_single_image(document, source_pdf: Path) -> int:
    """单图：移到与其垂直重叠的文字之后。"""
    overlap = _pdf_image_overlap(source_pdf)
    if overlap is None:
        return 0
    _, overlapping = overlap
    if not overlapping:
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
    return 1


def _first_section_elements(body) -> list:
    """取文档第一个节（单页）的顶层元素，遇到节分隔即停止。"""
    elements = []
    for elem in body:
        if elem.tag == f"{_W}sectPr":
            break
        elements.append(elem)
        if elem.tag == f"{_W}p":
            p_pr = elem.find(f"{_W}pPr")
            if p_pr is not None and p_pr.find(f"{_W}sectPr") is not None:
                break
    return elements


def _restore_multi_image(document, source_pdf: Path) -> int:
    """多图：把表格之后被 pdf2docx 堆到文末的图片移回表格之前。

    仅处理**单节（单页）文档**，且只移动第一个表格之后的顶层图片段落。
    多页文档的每一节都有自己的页眉页脚图和插图；旧实现遍历整个 body，会把
    所有页的图片都搬到第一页标题后，造成页数暴涨和图片错位，这里直接跳过。
    """
    body = document.element.body
    if sum(1 for _ in body.iter(f"{_W}sectPr")) > 1:
        return 0
    elements = _first_section_elements(body)
    tables = [elem for elem in elements if elem.tag == f"{_W}tbl"]
    if not tables:
        return 0
    first_table = tables[0]
    table_index = elements.index(first_table)
    moved = 0
    for index, elem in enumerate(elements):
        if index <= table_index:
            continue
        if elem.tag != f"{_W}p" or not elem.xpath(".//w:drawing"):
            continue
        parent = elem.getparent()
        if parent is None:
            continue
        parent.remove(elem)
        first_table.addprevious(elem)
        moved += 1
    return moved


def restore_title_center(docx_path: Path | DocumentObject) -> int:
    """把大字号标题从混合段落中拆出并居中，返回拆分数。

    pdf2docx 会把同一 y 行附近的文字合并成一个段落用 tab 分隔——标题「电子发票
    （普通发票）」(20pt) 与发票号/开票日期(9.5pt) 被塞进同一个 ``align=left``
    段落，标题既不居中也不独立。

    判定必须**相对本段正文**而不是绝对字号：卫生标准这类公文的正文本身就是 17–20 pt，
    按「≥15pt 即标题」会把每一行都拆成独立居中段落，实测把 61 页文档撑成 4371 段、
    336 页，且正文全被居中。现在只有同时满足三条才拆：

    1. 该 run 字号 ≥ ``max(_TITLE_MIN_PT, _TITLE_RATIO × 本段正文字号)``；
    2. 该 run 文字不超过 ``_TITLE_MAX_CHARS``（标题短，正文长）；
    3. 段内确实存在更小的正文 run（否则只可能整段是标题）。

    相邻的标题 run 合并成一个段落，避免一个标题被样式切碎后拆成多个空行。
    """
    try:
        import docx  # noqa: F401 - 确认依赖存在
    except ImportError:  # pragma: no cover - 可选依赖
        return 0

    document, owned = load_docx(docx_path)
    split = 0
    body = document.element.body
    for paragraph in list(body.findall(f"{_W}p")):
        split += _split_title_runs(paragraph, body)
    if split:
        commit_docx(document, docx_path, owned=owned)
    return split


def _split_title_runs(paragraph, body) -> int:
    """把段落内「明显大于本段正文」的连续 run 拆成独立居中段落；返回拆出的段落数。"""
    runs = paragraph.findall(f"{_W}r")
    if len(runs) < 2:
        return 0
    sizes = [(index, _run_font_size(run), _run_text(run)) for index, run in enumerate(runs)]
    sized = [(size, len(text.strip())) for _, size, text in sizes if size > 0]
    if not sized:
        return 0
    body_size = _weighted_median_size(sized)
    threshold = max(_TITLE_MIN_PT, _TITLE_RATIO * body_size)
    title_indices = [
        index
        for index, size, text in sizes
        if size >= threshold and 2 <= len(text.strip()) <= _TITLE_MAX_CHARS
    ]
    if not title_indices:
        return 0
    if len(title_indices) == len(runs):
        # 整段都是标题字号：只有本段本身很短（就是一条标题）才居中，长段不动。
        text_length = sum(len(text.strip()) for _, _, text in sizes)
        if text_length <= _TITLE_MAX_CHARS:
            _set_alignment(paragraph, "center")
        return 0

    from docx.oxml import OxmlElement

    parent = paragraph.getparent()
    if parent is None:
        return 0
    # 标题应排在原段落之前（PDF 中标题在最上方，发票号/日期在下方右侧）。
    anchor = paragraph
    split_count = 0
    for group in _consecutive_groups(title_indices):
        new_p = OxmlElement("w:p")
        new_pPr = OxmlElement("w:pPr")
        jc = OxmlElement("w:jc")
        jc.set(f"{_W}val", "center")
        new_pPr.append(jc)
        new_p.append(new_pPr)
        for index in group:
            new_p.append(runs[index])
        anchor.addprevious(new_p)
        split_count += 1
    if split_count:
        _remove_leading_tabs(paragraph)
    return split_count


def _consecutive_groups(indices: list[int]) -> list[list[int]]:
    """把 [1,2,5,6,7] 切成 [[1,2],[5,6,7]]。"""
    groups: list[list[int]] = []
    for index in indices:
        if groups and index == groups[-1][-1] + 1:
            groups[-1].append(index)
        else:
            groups.append([index])
    return groups


def _run_text(run) -> str:
    """取 run 的可见文字（``w:t`` 直接子节点）。"""
    text = run.find(f"{_W}t")
    return (text.text or "") if text is not None else ""


def _weighted_median_size(sized: list[tuple[float, int]]) -> float:
    """按字符数加权的字号中位数——正文占比大，标题只有一个 run 时不会被算成正文。"""
    ordered = sorted(sized)
    total = sum(weight for _, weight in ordered) or 1
    running = 0
    for size, weight in ordered:
        running += weight
        if running * 2 >= total:
            return size
    return ordered[-1][0]


def _run_font_size(run) -> float:
    """取 run 的字号（磅）；无显式字号时返回 0。"""
    rPr = run.find(f"{_W}rPr")
    if rPr is None:
        return 0.0
    sz = rPr.find(f"{_W}sz")
    if sz is None:
        return 0.0
    try:
        return int(sz.get(f"{_W}val", "0")) / 2
    except ValueError:
        return 0.0


def _set_alignment(paragraph, value: str) -> None:
    """设置段落对齐方式。"""
    from docx.oxml import OxmlElement

    pPr = paragraph.find(f"{_W}pPr")
    if pPr is None:
        pPr = OxmlElement("w:pPr")
        paragraph.insert(0, pPr)
    jc = pPr.find(f"{_W}jc")
    if jc is None:
        jc = OxmlElement("w:jc")
        pPr.append(jc)
    jc.set(f"{_W}val", value)


def _remove_leading_tabs(paragraph) -> None:
    """删除段落开头的空 run 和 tab run（标题拆出后留下的前导 tab）。"""
    for run in list(paragraph.findall(f"{_W}r")):
        has_text = run.find(f"{_W}t") is not None and (run.find(f"{_W}t").text or "").strip()
        has_tab = run.find(f"{_W}tab") is not None
        if not has_text and has_tab:
            paragraph.remove(run)
        elif has_text or not has_tab:
            break


def restore_degenerate_tables(docx_path: Path | DocumentObject, source_pdf: Path) -> int:
    """把 pdf2docx 退化的无框表格行还原为真实的行列结构，返回替换行数。

    pdf2docx 依赖框线切列，遇到「只有外框、内部无竖线」的表格（电子发票明细表）
    会把整块内容塞进一个横跨全行的单元格，用 ``\\t`` 分隔列、换行分隔行——行列
    结构完全丢失。这里用源 PDF 的文本坐标重建行列，替换退化行。

    流程：
    1. 从源 PDF 按水平框线切「带」，每带用文本坐标重建行列矩阵；
    2. 遍历 DOCX 表格行，找出退化行（单元格横跨全行 + 含多段多 tab）；
    3. 按 y 顺序把退化行与重建出矩阵的带一一对应；
    4. 扩展 tblGrid 到矩阵列数，退化行替换成重建的多行，其余行按比例调 gridSpan。
    """
    try:
        import docx  # noqa: F401 - 确认依赖存在
    except ImportError:  # pragma: no cover - 可选依赖
        return 0

    import pymupdf

    from .pdf_table_rebuild import detect_bands, rebuild_band

    pdf_document = pymupdf.open(str(source_pdf))
    try:
        # 显式按页索引遍历：pymupdf 的 Document 运行时可迭代，但类型存根未声明 __iter__。
        bands = [
            band
            for page_index in range(pdf_document.page_count)
            for band in detect_bands(pdf_document.load_page(page_index))
        ]
    finally:
        pdf_document.close()
    rebuilt = [rebuild_band(band) for band in bands]
    usable = [matrix for matrix in rebuilt if matrix]
    if not usable:
        return 0

    document, owned = load_docx(docx_path)
    replaced = 0
    for table in document.tables:
        replaced += _restore_table(table, usable)
    if replaced:
        commit_docx(document, docx_path, owned=owned)
    return replaced


# ---- 跨页重复表头 ----

# 列名多为名词短语，允许带括号说明（如「在何处参加何种形式（脱产/在职）学习」18 字）；
# 更长且带完整陈述语气的格子通常是表单说明/意见栏，不靠长度单独定罪，但阈值先挡住。
_HEADER_MAX_CELL_CHARS = 20
_HEADER_GROUP_MAX_CHARS = 30
_HEADER_BAD_MARKS = ("。", "！", "？", "；", ";", "!", "?")
# 单层列名表：列名行之后至少 2 行同构（空白模板的空数据行也算，gridSpan 一致即可）。
_HEADER_MIN_SAME_ROWS = 2
# 「分组标题 + 列名」两层表头：列名行之后至少 1 行同构，避免把键值表单的小节标题误标。
_HEADER_GROUP_MIN_SAME_ROWS = 1
# CT_TrPr 中排在 tblHeader 之前的子元素（仅列常见项）；遇到其余元素即插到其前。
_TR_HEADER_BEFORE = {
    "cnfStyle",
    "divId",
    "gridBefore",
    "gridAfter",
    "wBefore",
    "wAfter",
    "cantSplit",
    "trHeight",
}


def restore_repeated_table_headers(docx_path: Path | DocumentObject) -> int:
    """给高置信明细表的表头行加跨页重复标记（``w:tblHeader``），返回标记表数。

    pdf2docx 不写 ``w:tblHeader``，长表在 Word/WPS 里跨页后下一页没有列名。支持两种
    通用形态：

    * 单层列名行：首行多列、每格短且单段、无整句标点，其后至少 2 行 gridSpan 同构；
    * 两层表头：首行是更粗的合并分组标题（如「任现职以来获奖情况」），第二行才是列名，
      列名后至少 1 行与其同构。

    键值表单、意见栏、竖排标签表，以及「列名后的数据被整行合并、无同构行」的排版块
    都不标记。Word 仅在表格真正跨页时重复，单页表设置该标记没有可见副作用。
    """
    try:
        import docx  # noqa: F401 - 确认依赖存在
    except ImportError:  # pragma: no cover - 可选依赖
        return 0

    document, owned = load_docx(docx_path)
    marked = 0
    for table in document.tables:
        if _mark_repeated_header(table):
            marked += 1
    if marked:
        commit_docx(document, docx_path, owned=owned)
    return marked


def _row_grid_spans(tr) -> tuple[int, ...]:
    spans = []
    for tc in tr.findall(f"{_W}tc"):
        node = tc.find(f"{_W}tcPr/{_W}gridSpan")
        spans.append(int(node.get(f"{_W}val")) if node is not None else 1)
    return tuple(spans)


def _header_cell_ok(tc, max_chars: int) -> bool:
    text = _cell_text(tc)
    if not text or len(text) > max_chars:
        return False
    # 表头通常只有一段；多段往往是「姓/名」竖排标签拼在同一合并格里。
    if len(tc.findall(f"{_W}p")) > 1:
        return False
    return not any(mark in text for mark in _HEADER_BAD_MARKS)


def _looks_like_column_header(tr) -> bool:
    """多列短文本列名行：≥2 个物理单元格，每格非空、单段、无整句标点。"""
    cells = tr.findall(f"{_W}tc")
    if len(cells) < 2:
        return False
    return all(_header_cell_ok(tc, _HEADER_MAX_CELL_CHARS) for tc in cells)


def _looks_like_group_band(tr, finer_cell_count: int) -> bool:
    """比下一层列名更粗的分组标题行：单元格更少（有横向合并）、短且单段。"""
    cells = tr.findall(f"{_W}tc")
    if not cells or len(cells) >= finer_cell_count:
        return False
    return all(_header_cell_ok(tc, _HEADER_GROUP_MAX_CHARS) for tc in cells)


def _insert_header_flag(tr) -> None:
    tr_pr = tr.get_or_add_trPr()
    node = tr_pr.makeelement(f"{_W}tblHeader", {f"{_W}val": "true"})
    for child in tr_pr:
        local = child.tag.split("}", 1)[-1]
        if local not in _TR_HEADER_BEFORE:
            child.addprevious(node)
            return
    tr_pr.append(node)


def _mark_repeated_header(table) -> bool:
    rows = table._tbl.findall(f"{_W}tr")
    if len(rows) < 3:
        return False
    # 幂等：表头总是从第一行开始连续标记，首行已有标记即视为处理过。
    if rows[0].find(f"{_W}trPr/{_W}tblHeader") is not None:
        return False

    # 形态一：第一行就是列名行，其后有足够多同构数据行（空白模板的空行也算）。
    if _looks_like_column_header(rows[0]):
        signature = _row_grid_spans(rows[0])
        same = sum(1 for tr in rows[1:] if _row_grid_spans(tr) == signature)
        if same >= _HEADER_MIN_SAME_ROWS:
            _insert_header_flag(rows[0])
            return True

    # 形态二：合并分组标题 + 列名行，列名后至少一行同构数据。
    if len(rows) >= 3 and _looks_like_column_header(rows[1]):
        if _looks_like_group_band(rows[0], len(rows[1].findall(f"{_W}tc"))):
            signature = _row_grid_spans(rows[1])
            same = sum(1 for tr in rows[2:] if _row_grid_spans(tr) == signature)
            if same >= _HEADER_GROUP_MIN_SAME_ROWS:
                _insert_header_flag(rows[0])
                _insert_header_flag(rows[1])
                return True

    return False


def _restore_table(table, rebuilt_bands: list[list[list[str]]]) -> int:
    """替换单张表里的退化行；返回替换的行数。"""
    rows = list(table.rows)
    column_count = len(table.columns)
    degenerate_indices = [
        index for index, row in enumerate(rows) if _row_is_degenerate(row, column_count)
    ]
    if not degenerate_indices:
        return 0

    # 退化行按 y 顺序与检测出的带一一对应。覆盖不足（多为整段叙述/填写区被
    # 误判成明细行）的带不替换，但仍消耗一个带位，避免后续行整体错位。
    candidates: list[tuple[object, list[list[str]]]] = []
    band_cursor = 0
    for row_index in degenerate_indices:
        if band_cursor >= len(rebuilt_bands):
            break
        matrix = rebuilt_bands[band_cursor]
        band_cursor += 1
        if _matrix_covers_row(rows[row_index], matrix):
            candidates.append((rows[row_index], matrix))

    if not candidates:
        # 没有一行真要替换时绝不能动 tblGrid / gridSpan：否则会把原本正常、
        # 只是含多行文本合并格的表单按无关带的列数重排（跨页评审表 A/B 实测）。
        return 0

    # 目标列数只取本表实际采用矩阵的最大值，不使用跨表/跨页的全局最大列。
    target_columns = max(len(line) for _row, matrix in candidates for line in matrix)
    if target_columns > column_count:
        _expand_grid(table, target_columns, column_count)
        _rescale_spans(table, target_columns, column_count)

    replaced = 0
    for row, matrix in candidates:
        _replace_degenerate_row(table, row, matrix, target_columns)
        replaced += 1
    return replaced


def _content_chars(text: str) -> str:
    """只保留实义字符（中日韩 + 字母 + 数字），忽略空白与标点。"""
    return "".join(
        char
        for char in text
        if char.isdigit() or ("a" <= char.lower() <= "z") or "\u4e00" <= char <= "\u9fff"
    )


def _matrix_covers_row(row, matrix: list[list[str]], threshold: float = 0.85) -> bool:
    """重建矩阵是否覆盖了原行的实义字符，避免还原结构时丢文字。"""
    from collections import Counter

    # 直接取行内 tc：gridSpan 单元格在 row.cells 里会重复出现，会把覆盖度算低。
    tcs = row._tr.findall(f"{_W}tc")
    row_chars = _content_chars("".join(_cell_text(tc) for tc in tcs))
    if not row_chars:
        return True
    matrix_chars = Counter(_content_chars("".join("".join(line) for line in matrix)))
    covered = sum(min(count, matrix_chars[char]) for char, count in Counter(row_chars).items())
    return covered / len(row_chars) >= threshold


def _row_is_degenerate(row, column_count: int) -> bool:
    """行是否退化：只有一个横跨全行的 tc，且含多段多 tab。"""
    tcs = row._tr.findall(f"{_W}tc")
    if len(tcs) != 1:
        return False
    tc = tcs[0]
    tcPr = tc.find(f"{_W}tcPr")
    span = 1
    if tcPr is not None:
        grid_span = tcPr.find(f"{_W}gridSpan")
        if grid_span is not None:
            try:
                span = int(grid_span.get(f"{_W}val", "1"))
            except ValueError:
                span = 1
    if span < column_count:
        return False
    tab_count = len(tc.findall(f".//{_W}tab"))
    paragraph_count = len(tc.findall(f"{_W}p"))
    # 退化特征：单 tc 横跨全行 + 至少 2 个 tab（多列内容）+ 至少 2 段（多行内容）。
    return tab_count >= 2 and paragraph_count >= 2


def _expand_grid(table, target_columns: int, current_columns: int) -> None:
    """把 tblGrid 从 current_columns 列扩展到 target_columns 列。"""
    tbl = table._tbl
    grid = tbl.find(f"{_W}tblGrid")
    if grid is None:
        return
    cols = grid.findall(f"{_W}gridCol")
    if not cols:
        return
    total = sum(int(col.get(f"{_W}w", "0") or 0) for col in cols)
    new_width = max(total // target_columns, 100)
    for col in cols:
        col.set(f"{_W}w", str(new_width))
    from docx.oxml import OxmlElement

    for _ in range(target_columns - current_columns):
        col = OxmlElement("w:gridCol")
        col.set(f"{_W}w", str(new_width))
        grid.append(col)


def _rescale_spans(table, target_columns: int, current_columns: int) -> None:
    """按新列数等比例调整所有行的 gridSpan，使每行列数之和等于 target_columns。"""
    ratio = target_columns / current_columns
    for row in table.rows:
        tcs = row._tr.findall(f"{_W}tc")
        spans: list[int] = []
        for tc in tcs:
            tcPr = tc.find(f"{_W}tcPr")
            old = 1
            if tcPr is not None:
                grid_span = tcPr.find(f"{_W}gridSpan")
                if grid_span is not None:
                    try:
                        old = int(grid_span.get(f"{_W}val", "1"))
                    except ValueError:
                        old = 1
            spans.append(max(round(old * ratio), 1))
        # 修正四舍五入误差：把差值补到最大的那个 span 上。
        diff = target_columns - sum(spans)
        if diff != 0 and spans:
            biggest = spans.index(max(spans))
            spans[biggest] = max(spans[biggest] + diff, 1)
        for tc, span in zip(tcs, spans, strict=True):
            if span == 1:
                continue
            tcPr = tc.find(f"{_W}tcPr")
            if tcPr is None:
                from docx.oxml import OxmlElement

                tcPr = OxmlElement("w:tcPr")
                tc.insert(0, tcPr)
            grid_span = tcPr.find(f"{_W}gridSpan")
            if grid_span is None:
                from docx.oxml import OxmlElement

                grid_span = OxmlElement("w:gridSpan")
                tcPr.append(grid_span)
            grid_span.set(f"{_W}val", str(span))


def _replace_degenerate_row(table, row, matrix: list[list[str]], column_count: int) -> None:
    """把退化行替换成重建矩阵的多行。"""
    tr = row._tr
    parent = tr.getparent()
    if parent is None:
        return
    anchor = tr
    for line in matrix:
        new_tr = _build_row(line, column_count)
        anchor.addnext(new_tr)
        anchor = new_tr
    parent.remove(tr)


def _build_row(cells: list[str], column_count: int) -> object:
    """构建一个 w:tr，每列一个 tc；cells 不足时尾部补空 tc。"""
    from docx.oxml import OxmlElement

    tr = OxmlElement("w:tr")
    for index in range(column_count):
        text = cells[index] if index < len(cells) else ""
        tc = OxmlElement("w:tc")
        tcPr = OxmlElement("w:tcPr")
        tc.append(tcPr)
        p = OxmlElement("w:p")
        if text:
            run = OxmlElement("w:r")
            t = OxmlElement("w:t")
            t.text = xml_safe(text)
            t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            run.append(t)
            p.append(run)
        tc.append(p)
        tr.append(tc)
    return tr
