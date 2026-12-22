"""按源 PDF 矢量框线校正流式 DOCX 表格：边框显隐、虚实样式与伪拆行合并。

pdf2docx 只根据「有没有框线」切表，写进 Word 的单元格边框一律是实线
``single``；点线/虚线丢失，源页里没有的边界也可能被补成实线；某些段落带
（如准考证的「注意事项」）还会按视觉行拆成十几个整行单元格，Word 显示表
格网格线，源 PDF 这些行之间其实没有任何线。

这里不针对具体文件写关键词规则，而是把源 PDF 的矢量线段当作唯一真值：

1. 把 DOCX 表格每行去空白文字按顺序匹配回源 PDF 文本行，得到该行的源页、
   源 y 区间与表格 x 范围；匹配不完整的表格整张跳过（保守）。
2. 对同一源页、同一栏、相邻且源 PDF 之间没有横向框线的整行单元格行，合并
   成一个逻辑单元格（保留每段文字及段间距），消除伪拆行导致的网格线。
3. 每行按源 PDF 在该 y 区间内实际穿过的竖向框线还原列边界，按上下相邻行
   的间隙里实际存在的横向框线还原四边：有线才画，线型/线宽/颜色全部取自
   源 PDF（single / dotted / dashed）。

只处理能完整对齐源文本行的表格；对不上就保持 pdf2docx 原样输出。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

from ..docx_session import commit_docx, load_docx
from ..form_layout_geometry import _collect_rules
from ..form_layout_types import Rule
from .flow_match import _match_source_lines
from .flow_source import _compact, _source_pages

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查
    from docx.document import Document as DocumentObject

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_BORDER_EDGES = ("top", "left", "bottom", "right")
_ROW_EDGE_MIN_RULE = 4.0


@dataclass
class _RowInfo:
    tr: Any
    cells: list[Any]
    matched: list[dict]
    page: int
    top: float
    bottom: float
    x0: float
    x1: float


@dataclass(frozen=True)
class _Edge:
    style: str
    width: float
    color: str


def restore_table_rules(docx_path: Path | DocumentObject, source_pdf: Path) -> int:
    """按源 PDF 矢量框线恢复流式 DOCX 表格边框与逻辑行，返回改动表格数。"""
    try:
        import docx  # noqa: F401 - 确认依赖存在
    except ImportError:  # pragma: no cover - 可选依赖
        return 0

    document, owned = load_docx(docx_path)
    tables = list(document.tables)
    if not tables:
        return 0

    source_pages = _source_pages(Path(source_pdf))
    source_lines = [line for page in source_pages for line in page["lines"]]
    if not source_lines:
        return 0
    page_widths = {int(page["page"]): float(page["width"]) for page in source_pages}

    rules_by_page = _page_rules(Path(source_pdf))
    if not rules_by_page:
        return 0

    cursor = 0
    changed_tables = 0
    for table in tables:
        cursor, changed = _restore_one_table(
            table, source_lines, rules_by_page, page_widths, cursor
        )
        if changed:
            changed_tables += 1
    if changed_tables:
        commit_docx(document, docx_path, owned=owned)
    return changed_tables


def _page_rules(source_pdf: Path) -> dict[int, list[Rule]]:
    pymupdf = load_pymupdf()
    document = pymupdf.open(str(source_pdf))
    result: dict[int, list[Rule]] = {}
    try:
        for index, page in enumerate(document):
            horizontal, vertical = _collect_rules(page)
            result[index] = [*horizontal, *vertical]
    finally:
        document.close()
    return result


def _restore_one_table(
    table,
    source_lines: list[dict],
    rules_by_page,
    page_widths: dict[int, float],
    cursor: int,
) -> tuple[int, bool]:
    """处理一张表；返回 (新的源行游标, 是否改动)。"""
    trs = table._tbl.findall(f"{_W}tr")
    if not trs:
        return cursor, False
    grid_columns = _grid_column_count(table._tbl)
    row_infos: list[_RowInfo] = []
    matched_any = False
    had_nonempty = False
    scan_cursor = cursor
    for tr in trs:
        cells = tr.findall(f"{_W}tc")
        text = _row_text(tr)
        if not text:
            # 空行不参与匹配，也不单独改边框；表内出现空行时整表转保守跳过。
            if cells:
                return cursor, False
            continue
        had_nonempty = True
        matched = _match_source_lines(text, source_lines, scan_cursor)
        if matched is None:
            return cursor, False
        lines, scan_cursor = matched
        page = lines[0]["page"]
        if any(line["page"] != page for line in lines):
            return cursor, False
        boxes = [line["raw"]["bbox"] for line in lines]
        row_infos.append(
            _RowInfo(
                tr=tr,
                cells=cells,
                matched=lines,
                page=page,
                top=min(float(box[1]) for box in boxes),
                bottom=max(float(box[3]) for box in boxes),
                x0=min(float(box[0]) for box in boxes),
                x1=max(float(box[2]) for box in boxes),
            )
        )
        matched_any = True
    if not had_nonempty or not matched_any or not row_infos:
        return cursor, False

    table_x0 = min(info.x0 for info in row_infos)
    table_x1 = max(info.x1 for info in row_infos)

    merged = _merge_vertical_line_rows(
        row_infos, rules_by_page, page_widths, grid_columns, table_x0, table_x1
    )
    if not merged:
        return cursor, False
    rows_merged = len(merged) < len(row_infos)

    changed = False
    for index, info in enumerate(merged):
        prev_info = merged[index - 1] if index > 0 else None
        next_info = merged[index + 1] if index + 1 < len(merged) else None
        page_width = page_widths.get(info.page, 0.0)
        boundaries = _vertical_boundaries(
            rules_by_page.get(info.page, []), info.top, info.bottom, 0.0, page_width + 1.0
        )
        if len(boundaries) < 2:
            continue
        # 首行/末行所在带可能很高（正文实际只占几行，外框一直延伸到页底），
        # 用框线自身起止位置作为搜索边界，不能只看文字下方 16pt。
        top_limit = min(rule.start for rule in boundaries)
        bottom_limit = max(rule.end for rule in boundaries)
        top_interval = _boundary_interval(prev_info, info, is_top=True, outer_limit=top_limit)
        bottom_interval = _boundary_interval(
            next_info, info, is_top=False, outer_limit=bottom_limit
        )
        pairs = _cell_boundary_pairs(info.cells, boundaries)
        if pairs is None:
            continue
        page_rules = rules_by_page.get(info.page, [])
        for tc, (left_boundary, right_boundary) in zip(info.cells, pairs, strict=True):
            if _has_vertical_merge(tc):
                continue
            cell_left = left_boundary.pos
            cell_right = right_boundary.pos
            top_rule = _find_horizontal_rule(page_rules, top_interval, cell_left, cell_right)
            bottom_rule = _find_horizontal_rule(page_rules, bottom_interval, cell_left, cell_right)
            edges = {
                "top": _to_edge(top_rule),
                "left": _to_edge(left_boundary),
                "bottom": _to_edge(bottom_rule),
                "right": _to_edge(right_boundary),
            }
            if _set_cell_borders(tc, edges):
                changed = True
    if changed:
        _clear_table_borders(table._tbl)
    return scan_cursor, changed or rows_merged


# ---- 匹配与合并 ----


def _row_text(tr) -> str:
    return _compact("".join(node.text or "" for node in tr.iter(f"{_W}t")))


def _cell_text(tc) -> str:
    return _compact("".join(node.text or "" for node in tc.iter(f"{_W}t")))


def _grid_column_count(tbl) -> int:
    grid = tbl.find(f"{_W}tblGrid")
    if grid is None:
        return 0
    return len(grid.findall(f"{_W}gridCol"))


def _cell_span(tc) -> int:
    grid_span = tc.find(f"{_W}tcPr/{_W}gridSpan")
    if grid_span is None:
        return 1
    try:
        return max(1, int(grid_span.get(f"{_W}val") or 1))
    except ValueError:
        return 1


def _is_full_width_single(row: _RowInfo, grid_columns: int) -> bool:
    if len(row.cells) != 1:
        return False
    if grid_columns and _cell_span(row.cells[0]) < grid_columns:
        return False
    return not _has_complex_content(row.cells[0])


def _has_complex_content(tc) -> bool:
    tags = (
        f"{_W}tbl",
        f"{_W}drawing",
        f"{_W}pict",
        f"{_W}object",
        f"{_W}sectPr",
    )
    return any(element.tag in tags for element in tc.iter())


def _has_vertical_merge(tc) -> bool:
    return tc.find(f"{_W}tcPr/{_W}vMerge") is not None


def _merge_vertical_line_rows(
    rows: list[_RowInfo],
    rules_by_page: dict[int, list[Rule]],
    page_widths: dict[int, float],
    grid_columns: int,
    table_x0: float,
    table_x1: float,
) -> list[_RowInfo]:
    """把同一单栏区域里被按视觉行拆开的整行合并为一个逻辑行。"""
    result: list[_RowInfo] = []
    for row in rows:
        if not result or not _can_merge_with(
            result[-1],
            row,
            rules_by_page,
            page_widths,
            grid_columns,
            table_x0,
            table_x1,
        ):
            result.append(replace(row))
            continue
        keep = result[-1]
        _append_cell_paragraphs(keep.cells[0], row.cells[0])
        _sum_row_heights(keep.tr, [keep.tr, row.tr])
        parent = row.tr.getparent()
        if parent is not None:
            parent.remove(row.tr)
        keep.matched = [*keep.matched, *row.matched]
        keep.bottom = row.bottom
        keep.x0 = min(keep.x0, row.x0)
        keep.x1 = max(keep.x1, row.x1)
    return result


def _can_merge_with(
    prev: _RowInfo,
    current: _RowInfo,
    rules_by_page: dict[int, list[Rule]],
    page_widths: dict[int, float],
    grid_columns: int,
    table_x0: float,
    table_x1: float,
) -> bool:
    if prev.page != current.page:
        return False
    if not _is_full_width_single(prev, grid_columns) or not _is_full_width_single(
        current, grid_columns
    ):
        return False
    if current.top < prev.bottom - 2.0:
        return False
    page_width = page_widths.get(prev.page, 0.0) + 1.0
    prev_boundaries = _vertical_boundaries(
        rules_by_page.get(prev.page, []), prev.top, prev.bottom, 0.0, page_width
    )
    current_boundaries = _vertical_boundaries(
        rules_by_page.get(current.page, []), current.top, current.bottom, 0.0, page_width
    )
    if len(prev_boundaries) != 2 or len(current_boundaries) != 2:
        return False
    if abs(prev_boundaries[0].pos - current_boundaries[0].pos) > 2.0:
        return False
    if abs(prev_boundaries[1].pos - current_boundaries[1].pos) > 2.0:
        return False
    span_x0 = min(table_x0, prev_boundaries[0].pos)
    span_x1 = max(table_x1, prev_boundaries[1].pos)
    if (
        _find_horizontal_rule(
            rules_by_page.get(prev.page, []),
            (prev.bottom - 1.5, current.top + 1.5),
            span_x0,
            span_x1,
        )
        is not None
    ):
        return False
    return True


def _append_cell_paragraphs(target_tc, source_tc) -> None:
    target_paragraphs = target_tc.findall(f"{_W}p")
    moved = source_tc.findall(f"{_W}p")
    if not moved:
        return
    # 只有目标格最后一段为空且源格有内容时才丢掉空壳段，避免多出空行。
    if (
        target_paragraphs
        and not _cell_paragraph_text(target_paragraphs[-1])
        and any(_cell_paragraph_text(p) for p in moved)
    ):
        target_tc.remove(target_paragraphs[-1])
    for paragraph in moved:
        target_tc.append(paragraph)


def _cell_paragraph_text(paragraph) -> str:
    return "".join(node.text or "" for node in paragraph.iter(f"{_W}t")).strip()


def _sum_row_heights(keep_tr, trs: list) -> None:
    total = 0
    found = False
    for tr in trs:
        height = tr.find(f"{_W}trPr/{_W}trHeight")
        if height is None:
            continue
        try:
            total += int(height.get(f"{_W}val") or 0)
            found = True
        except ValueError:
            continue
    if not found:
        return
    tr_pr = keep_tr.find(f"{_W}trPr")
    if tr_pr is None:
        from docx.oxml import OxmlElement

        tr_pr = OxmlElement("w:trPr")
        keep_tr.insert(0, tr_pr)
    height = tr_pr.find(f"{_W}trHeight")
    if height is None:
        from docx.oxml import OxmlElement

        height = OxmlElement("w:trHeight")
        tr_pr.append(height)
    height.set(f"{_W}val", str(max(1, total)))
    height.set(f"{_W}hRule", "atLeast")


# ---- 源框线几何 ----


def _vertical_boundaries(
    page_rules: list[Rule], y0: float, y1: float, x_min: float, x_max: float
) -> list[Rule]:
    """返回穿过 [y0, y1] 这一行的竖向框线（同 x 合并，取最长段）。"""
    minimum_length = max(_ROW_EDGE_MIN_RULE, (y1 - y0) * 0.4)
    chosen: list[Rule] = []
    for rule in page_rules:
        if rule.horizontal or rule.length < minimum_length:
            continue
        if rule.pos < x_min or rule.pos > x_max:
            continue
        if rule.start > y0 + 1.5 or rule.end < y1 - 1.5:
            continue
        existing = next((item for item in chosen if abs(item.pos - rule.pos) <= 1.2), None)
        if existing is None:
            chosen.append(rule)
        elif rule.length > existing.length:
            chosen[chosen.index(existing)] = rule
    chosen.sort(key=lambda item: item.pos)
    return chosen


def _cell_boundary_pairs(cells: list, boundaries: list[Rule]) -> list[tuple[Rule, Rule]] | None:
    """把物理单元格依次映射到行内实际存在的竖向边界对。"""
    gap_count = len(boundaries) - 1
    if gap_count < len(cells):
        return None
    if gap_count == len(cells):
        return [(boundaries[index], boundaries[index + 1]) for index in range(len(cells))]
    spans = [_cell_span(tc) for tc in cells]
    total = sum(spans)
    if total <= 0:
        return None
    indices = [0]
    cumulative = 0
    for span in spans[:-1]:
        cumulative += span
        index = round(cumulative / total * gap_count)
        if index <= indices[-1]:
            return None
        indices.append(index)
    indices.append(gap_count)
    if any(right <= left for left, right in zip(indices, indices[1:], strict=False)):
        return None
    return [(boundaries[indices[i]], boundaries[indices[i + 1]]) for i in range(len(cells))]


def _boundary_interval(
    neighbor: _RowInfo | None,
    row: _RowInfo,
    *,
    is_top: bool,
    outer_limit: float | None = None,
) -> tuple[float, float]:
    """上下边界的搜索区间：行与行之间是两行文字之间的空隙；首尾行延伸到外框。"""
    if is_top:
        if neighbor is not None and neighbor.page == row.page:
            return neighbor.bottom - 1.5, row.top + 1.5
        return (
            min(row.top - 16.0, outer_limit - 1.5) if outer_limit is not None else row.top - 16.0,
            row.top + 0.5,
        )
    if neighbor is not None and neighbor.page == row.page:
        return row.bottom - 1.5, neighbor.top + 1.5
    return (
        row.bottom - 0.5,
        max(row.bottom + 16.0, outer_limit + 1.5) if outer_limit is not None else row.bottom + 16.0,
    )


def _find_horizontal_rule(
    page_rules: list[Rule],
    interval: tuple[float, float] | None,
    x0: float,
    x1: float,
) -> Rule | None:
    if interval is None:
        return None
    low, high = sorted(interval)
    width = max(1.0, x1 - x0)
    best: Rule | None = None
    best_score = -1.0
    midpoint = (low + high) / 2
    for rule in page_rules:
        if not rule.horizontal:
            continue
        if rule.pos < low - 0.5 or rule.pos > high + 0.5:
            continue
        overlap = min(x1, rule.end) - max(x0, rule.start)
        coverage = overlap / width
        if coverage < 0.75:
            continue
        score = coverage - abs(rule.pos - midpoint) * 0.001
        if score > best_score:
            best = rule
            best_score = score
    return best


def _to_edge(rule: Rule | None) -> _Edge | None:
    if rule is None:
        return None
    color = "".join(f"{max(0, min(255, round(channel * 255))):02X}" for channel in rule.color)
    return _Edge(style=rule.style or "single", width=rule.width, color=color or "000000")


# ---- OOXML 写出 ----


def _clear_table_borders(tbl) -> None:
    tbl_pr = tbl.find(f"{_W}tblPr")
    if tbl_pr is None:
        return
    borders = tbl_pr.find(f"{_W}tblBorders")
    if borders is not None:
        tbl_pr.remove(borders)
    borders = tbl_pr.makeelement(f"{_W}tblBorders", {})
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        node = borders.makeelement(f"{_W}{edge}", {f"{_W}val": "none"})
        borders.append(node)
    after = {"shd", "tblLayout", "tblCellMar", "tblLook", "tblCaption", "tblDescription"}
    inserted = False
    for child in list(tbl_pr):
        if child.tag.rsplit("}", 1)[-1] in after:
            child.addprevious(borders)
            inserted = True
            break
    if not inserted:
        tbl_pr.append(borders)


def _set_cell_borders(tc, edges: dict[str, _Edge | None]) -> bool:
    tc_pr = tc.find(f"{_W}tcPr")
    if tc_pr is None:
        from docx.oxml import OxmlElement

        tc_pr = OxmlElement("w:tcPr")
        tc.insert(0, tc_pr)
    existing = tc_pr.find(f"{_W}tcBorders")
    desired = tuple(_edge_signature(edge, edges.get(edge)) for edge in _BORDER_EDGES)
    if (
        existing is not None
        and tuple(_existing_signature(existing, edge) for edge in _BORDER_EDGES) == desired
    ):
        return False
    if existing is not None:
        tc_pr.remove(existing)
    borders = tc_pr.makeelement(f"{_W}tcBorders", {})
    for edge in _BORDER_EDGES:
        spec = edges.get(edge)
        node = borders.makeelement(f"{_W}{edge}", {})
        if spec is None:
            node.set(f"{_W}val", "nil")
        else:
            node.set(f"{_W}val", spec.style)
            node.set(f"{_W}sz", str(max(2, min(96, round(spec.width * 8)))))
            node.set(f"{_W}space", "0")
            node.set(f"{_W}color", spec.color)
        borders.append(node)
    # CT_TcPr 顺序：tcBorders 必须位于 shd/noWrap/tcMar/vAlign 等之前。
    after = {
        "shd",
        "noWrap",
        "tcMar",
        "textDirection",
        "tcFitText",
        "vAlign",
        "hideMark",
        "headers",
        "cellIns",
        "cellDel",
        "cellMerge",
    }
    inserted = False
    for child in list(tc_pr):
        local = child.tag.rsplit("}", 1)[-1]
        if local in after:
            child.addprevious(borders)
            inserted = True
            break
    if not inserted:
        tc_pr.append(borders)
    return True


def _edge_signature(edge: str, spec: _Edge | None) -> tuple[str, str, str, str]:
    if spec is None:
        return (edge, "nil", "", "")
    return (
        edge,
        spec.style,
        str(max(2, min(96, round(spec.width * 8)))),
        spec.color,
    )


def _existing_signature(borders, edge: str) -> tuple[str, str, str, str]:
    node = borders.find(f"{_W}{edge}") if borders is not None else None
    if node is None and borders is not None and edge == "left":
        node = borders.find(f"{_W}start")
    if node is None and borders is not None and edge == "right":
        node = borders.find(f"{_W}end")
    if node is None:
        return (edge, "nil", "", "")
    return (
        edge,
        node.get(f"{_W}val") or "nil",
        node.get(f"{_W}sz") or "",
        node.get(f"{_W}color") or "",
    )
