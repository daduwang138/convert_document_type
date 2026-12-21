"""DOCX 表格还原：合并列展开、退化表格重建、跨页重复表头补写。

从 ``docx_layout_fidelity`` 拆出；对外仍由该模块门面 re-export。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from ..docx_session import commit_docx, load_docx
from ..xml_text import xml_safe

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查
    from docx.document import Document as DocumentObject


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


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

    from ..pdf_table_rebuild import detect_bands, rebuild_band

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


# 多级表头最多向上回溯的层数（含列名行），避免把大段短文本叙述块误判成表头。
_HEADER_MAX_LEVELS = 5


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
    """给高置信明细表补跨页重复表头，返回标记/补表头的表数。

    pdf2docx 不写 ``w:tblHeader``，长表在 Word/WPS 里跨页后下一页没有列名；
    跨页时还会把同一张表切成两个独立 Word 表，若续页没有重复表头，第二张表
    首行实际是数据行，不能误标成表头。支持：

    * 单层列名行：首行多列、每格短且单段、无整句标点，其后至少 2 行 gridSpan 同构；
    * 多层表头（2–5 层）：从最细的列名行向上逐层回溯，每层都比下一层更粗（物理单元格
      更少）、短且单段、无整句标点，列名行后至少 1 行同构；列名行与所有分组行一起标记
      ``w:tblHeader``；
    * 续页无重复表头：上一页最后一张表有表头且与下一页开头表同列宽，两页之间只有
      空段/页码，续页首行不是重复表头时，把上一表表头行复制到续页表顶部并标记
      ``w:tblHeader``（原数据行不被误标）。

    键值表单、意见栏、竖排标签表，以及「列名后的数据被整行合并、无同构行」的排版块
    都不标记。Word 仅在表格真正跨页时重复，单页表设置该标记没有可见副作用。
    """
    try:
        import docx  # noqa: F401 - 确认依赖存在
    except ImportError:  # pragma: no cover - 可选依赖
        return 0

    from docx.table import Table

    document, owned = load_docx(docx_path)
    body = document.element.body
    marked = 0
    page = 0
    previous_tbl = None
    previous_page = -1
    previous_headers: list = []
    since_previous: list = []

    for child in list(body):
        if child.tag == f"{_W}sectPr":
            continue
        if child.tag == f"{_W}tbl":
            table = Table(child, document)
            inserted = False
            if (
                previous_tbl is not None
                and page == previous_page + 1
                and previous_headers
                and _between_is_page_furniture(since_previous)
                and _same_table_grid(previous_tbl, child)
                and _continuation_geometry_matches(previous_headers, child)
            ):
                rows = child.findall(f"{_W}tr")
                if rows and not _row_matches_header(rows, previous_headers):
                    inserted = _prepend_header_rows(child, previous_headers)
            if inserted:
                marked += 1
                previous_headers = _leading_header_rows(child)
            elif _mark_repeated_header(table):
                marked += 1
                previous_headers = _leading_header_rows(child)
            else:
                previous_headers = _leading_header_rows(child)
            previous_tbl = child
            previous_page = page
            since_previous = []
            continue
        if previous_tbl is not None:
            since_previous.append(child)
        if _is_page_section_break(child):
            page += 1

    if marked:
        commit_docx(document, docx_path, owned=owned)
    return marked


_PAGE_FURNITURE = re.compile(r"^[\s—–\-_]*\d+[\s—–\-_]*$")


def _is_page_section_break(paragraph) -> bool:
    """段落内嵌分节符是否为真正的换页/换节，排除连续分节与分栏。"""
    if paragraph.tag != f"{_W}p":
        return False
    sect = paragraph.find(f"{_W}pPr/{_W}sectPr")
    if sect is None:
        return False
    kind = sect.find(f"{_W}type")
    return kind is None or kind.get(f"{_W}val") not in {"continuous", "nextColumn"}


def _between_is_page_furniture(children: list) -> bool:
    """两页表格之间只允许空段、页码或分页/分节段，出现正文即不算续表。"""
    for child in children:
        if child.tag != f"{_W}p":
            return False
        text = "".join(node.text or "" for node in child.iter(f"{_W}t")).strip()
        if text and not _PAGE_FURNITURE.match(text):
            return False
    return True


def _table_grid_widths(tbl) -> tuple[int, ...]:
    grid = tbl.find(f"{_W}tblGrid")
    if grid is None:
        return ()
    widths = []
    for column in grid.findall(f"{_W}gridCol"):
        try:
            widths.append(int(column.get(f"{_W}w", "0") or 0))
        except ValueError:
            widths.append(0)
    return tuple(widths)


def _same_table_grid(previous_tbl, current_tbl) -> bool:
    """续页表判定要求列数相同、列宽一致（容差 5%，兼容分页像素取整）。"""
    left = _table_grid_widths(previous_tbl)
    right = _table_grid_widths(current_tbl)
    if left and right:
        if len(left) != len(right):
            return False
        for a, b in zip(left, right, strict=True):
            tolerance = max(20, int(max(abs(a), abs(b)) * 0.05))
            if abs(a - b) > tolerance:
                return False
        return True
    prev_rows = previous_tbl.findall(f"{_W}tr")
    cur_rows = current_tbl.findall(f"{_W}tr")
    if not prev_rows or not cur_rows:
        return False
    return len(prev_rows[0].findall(f"{_W}tc")) == len(cur_rows[0].findall(f"{_W}tc"))


def _continuation_geometry_matches(header_rows: list, current_tbl) -> bool:
    """续页首行单元格结构要与表头最细一层列名行同构。"""
    rows = current_tbl.findall(f"{_W}tr")
    if not rows or not header_rows:
        return False
    return _row_grid_spans(rows[0]) == _row_grid_spans(header_rows[-1])


def _leading_header_rows(tbl) -> list:
    rows = tbl.findall(f"{_W}tr")
    flagged = []
    for row in rows:
        if row.find(f"{_W}trPr/{_W}tblHeader") is None:
            break
        flagged.append(row)
    return flagged


def _row_text_signature(row) -> tuple[str, ...]:
    return tuple(re.sub(r"\s+", "", _cell_text(tc)).lower() for tc in row.findall(f"{_W}tc"))


def _row_matches_header(rows: list, header_rows: list) -> bool:
    """续页首行是否已经是上一页表头（源 PDF 自己重复了表头）。"""
    if not rows or not header_rows:
        return False
    return any(
        _row_text_signature(rows[0]) == _row_text_signature(header) for header in header_rows
    )


def _prepend_header_rows(tbl, header_rows: list) -> bool:
    """把上一页表头行复制到续表顶部并标记 tblHeader，返回是否插入。"""
    import copy

    first = tbl.find(f"{_W}tr")
    if first is None or not header_rows:
        return False
    for header in header_rows:
        clone = copy.deepcopy(header)
        if clone.find(f"{_W}trPr/{_W}tblHeader") is None:
            _insert_header_flag(clone)
        first.addprevious(clone)
    return True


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
    """列名上方的分组标题行：单元格数不多于下一层、短且单段。

    多级表头允许两层分组键数量相同（如「上半年/下半年」下再分「一季度/三季度」），
    因此不强制严格变少；但仍要求每格短、单段、无整句标点，并依赖下方同构数据行兜底。
    """
    cells = tr.findall(f"{_W}tc")
    if not cells or len(cells) > finer_cell_count:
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

    # 从可能的列名行由浅入深查找：索引 0 是单层表头；索引 1 是「分组 + 列名」两层；
    # 更大索引对应 3–5 层多级表头。必须能一路向上回溯到首行才接受，避免从半截
    # 数据行误认表头。
    max_header_index = min(len(rows) - 2, _HEADER_MAX_LEVELS - 1)
    for header_index in range(max_header_index + 1):
        if not _looks_like_column_header(rows[header_index]):
            continue
        signature = _row_grid_spans(rows[header_index])
        same = sum(1 for tr in rows[header_index + 1 :] if _row_grid_spans(tr) == signature)
        min_same = _HEADER_MIN_SAME_ROWS if header_index == 0 else _HEADER_GROUP_MIN_SAME_ROWS
        if same < min_same:
            continue
        if header_index > 0 and not all(
            _looks_like_group_band(
                rows[index],
                len(rows[index + 1].findall(f"{_W}tc")),
            )
            for index in range(header_index)
        ):
            continue
        for row in rows[: header_index + 1]:
            _insert_header_flag(row)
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
