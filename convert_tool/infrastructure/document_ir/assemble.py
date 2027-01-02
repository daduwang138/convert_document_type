"""把版面模型（P1-04 区域/阅读顺序 + P1-06 标题/列表）补齐为可渲染的语义文档模型。

`build_document_layout` 只产出几何区域与源行，`classify_document_headings_lists`
只给文字区域写入段落块（标题/列表/正文）。渲染器还需要三类块对象：

- 表格：`RegionType.TABLE` 区域对应 `Table`（网格、单元格、表头行数）；
- 图片：`RegionType.FIGURE` 区域对应 `Figure`（内嵌位图引用 data URI）；
- 图注/表注：`RegionType.CAPTION` 区域就近挂到表格/图片对象上，挂不上的保留为
  `Paragraph(role=CAPTION)`；公式区域写成 `Formula`。

本模块负责补齐这些块；渲染器仍然只读 `DocumentModel`、不接触 PDF。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from ..pymupdf_compat import load_pymupdf
from .headings_lists import classify_document_headings_lists, outline_items_from_toc
from .model import (
    Box,
    Caption,
    Cell,
    DocumentModel,
    Evidence,
    Figure,
    Formula,
    Page,
    ParagraphRole,
    Provenance,
    Region,
    RegionType,
    Source,
    Table,
)
from .paragraphs import lines_to_paragraph
from .regions import build_document_layout

# 图注与图表对象的距离上限（pt）：再远就不认为是同一个对象的题注。
_CAPTION_MAX_GAP = 36.0
# 题注与对象水平方向的最小重叠比例（相对两者中较窄的一个）。
_CAPTION_MIN_X_OVERLAP = 0.2


def _box_area(box: Box) -> float:
    return max(0.0, box.width) * max(0.0, box.height)


def _intersection_area(box: Box, other: Box) -> float:
    width = min(box.x1, other.x1) - max(box.x0, other.x0)
    height = min(box.y1, other.y1) - max(box.y0, other.y0)
    return max(0.0, width) * max(0.0, height)


def _overlap_ratio(box: Box, other: Box) -> float:
    """交集面积 / 较小矩形面积（0~1），用于把检测框与版面区域配对。"""
    smaller = min(_box_area(box), _box_area(other))
    if smaller <= 0:
        return 0.0
    return _intersection_area(box, other) / smaller


def _raw_bbox_size(bbox: Any) -> tuple[float, float] | None:
    """兼容 PyMuPDF 的 4 元组 bbox 与测试替身里的 `Box` 对象。"""
    if bbox is None:
        return None
    if hasattr(bbox, "x0") and hasattr(bbox, "x1") and hasattr(bbox, "y0") and hasattr(bbox, "y1"):
        return (
            max(float(bbox.x1) - float(bbox.x0), 1.0),
            max(float(bbox.y1) - float(bbox.y0), 1.0),
        )
    try:
        if len(bbox) >= 4:
            return (
                max(float(bbox[2]) - float(bbox[0]), 1.0),
                max(float(bbox[3]) - float(bbox[1]), 1.0),
            )
    except TypeError:
        return None
    return None


def _expand_packed_rows(
    extracted: Sequence[Sequence[Any]],
    header_rows: int,
    raw_rows: Sequence[Any],
) -> list[tuple[list[str], int | None, float | None]]:
    """把 PyMuPDF 压成单行的多行表体按换行拆回多行。

    三线表/统计公报表只有表头横线时，``find_tables()`` 常把整段表体压成一行，
    每个单元格是等行数的换行文本（如产品、单位、产量、增速四列各 9 行）。
    仅在所有非空单元格都含换行且行数完全一致时拆分，避免误拆正常多行文本。
    """
    plain: list[tuple[list[str], int | None, float | None]] = [
        ([str(v or "").strip() for v in row], idx, None) for idx, row in enumerate(extracted)
    ]
    if len(extracted) > 3:
        return plain
    expanded: list[tuple[list[str], int | None, float | None]] = []
    for r, row in enumerate(extracted):
        values = [str(v or "").strip() for v in row]
        if (
            r >= max(header_rows, 1)
            and len(values) >= 2
            and all(value and "\n" in value for value in values)
        ):
            parts = [
                [line.strip() for line in value.splitlines() if line.strip()] for value in values
            ]
            counts = {len(part) for part in parts}
            if len(counts) == 1:
                count = next(iter(counts))
                if count >= 2:
                    bbox = getattr(raw_rows[r], "bbox", None) if r < len(raw_rows) else None
                    size = _raw_bbox_size(bbox)
                    height = size[1] / count if size is not None else None
                    for index in range(count):
                        expanded.append(([part[index] for part in parts], None, height))
                    continue
        expanded.append((values, r, None))
    return expanded


def _table_from_raw(
    table: Any, box: Box, provenance_evidence: Evidence, provenance_confidence: float
) -> Table | None:
    """把 PyMuPDF `find_tables()` 的表格对象转成模型 `Table`（含合并单元格跨度）。"""
    try:
        extracted = table.extract() or []
    except Exception:
        return None
    if not extracted:
        return None
    raw_rows = getattr(table, "rows", None) or []
    n_cols = max((len(row) for row in extracted), default=0)
    if not extracted or n_cols <= 0:
        return None
    header_rows = int(getattr(table, "header_rows", 0) or 0)
    if header_rows <= 0 and len(extracted) >= 2:
        # PyMuPDF 1.28 的 Table 没有 header_rows 字段，表头在 ``table.header``：
        # ``external=False`` 表示首行即表头（表头行在表格框内）；``external=True`` 是框外
        # 独立表头行，不属于 rows，不能算作重复表头。
        header = getattr(table, "header", None)
        if header is not None and getattr(header, "external", True) is False:
            header_rows = 1
    expanded = _expand_packed_rows(extracted, header_rows, raw_rows)
    n_rows = len(expanded)
    if n_rows <= 0:
        return None

    def cell_boxes(row_index: int | None) -> Sequence[Any] | None:
        if row_index is not None and row_index < len(raw_rows):
            boxes = getattr(raw_rows[row_index], "cells", None)
            if boxes is not None:
                return boxes
        return None

    def is_covered(row_index: int, col_index: int) -> bool:
        row = extracted[row_index] if row_index < len(extracted) else ()
        if col_index < len(row):
            return not (row[col_index] or "").strip()
        return True

    cells: list[Cell] = []
    for r, (row, source_row, _height) in enumerate(expanded):
        raw = cell_boxes(source_row)
        for c, value in enumerate(row):
            text = (value or "").strip()
            if not text:
                continue
            row_span = 1
            col_span = 1
            if raw is not None and source_row is not None and c < len(raw) and raw[c] is not None:
                bbox = raw[c]
                while c + col_span < n_cols and c + col_span < len(raw):
                    if is_covered(source_row, c + col_span) and raw[c + col_span] in (bbox, None):
                        col_span += 1
                    else:
                        break
                rr = source_row + 1
                while rr < len(extracted):
                    if not is_covered(rr, c):
                        break
                    below = cell_boxes(rr)
                    if below is None or c >= len(below) or below[c] not in (bbox, None):
                        break
                    row_span += 1
                    rr += 1
            cells.append(
                Cell(
                    text=text,
                    row=r,
                    col=c,
                    row_span=row_span,
                    col_span=col_span,
                    is_header=r < header_rows,
                )
            )
    if not cells:
        return None
    column_widths: list[float] = []
    first_cells = getattr(raw_rows[0], "cells", None) if raw_rows else None
    if first_cells is not None and len(first_cells) >= n_cols:
        for c in range(n_cols):
            size = _raw_bbox_size(first_cells[c])
            if size is not None:
                column_widths.append(size[0])
    if len(column_widths) != n_cols or sum(column_widths) <= 0:
        column_widths = [max(box.width, 1.0) / n_cols] * n_cols
    else:
        scale = max(box.width, 1.0) / sum(column_widths)
        column_widths = [w * scale for w in column_widths]
    row_heights: list[float] = []
    for _row, source_row, synthetic_height in expanded:
        if synthetic_height is not None:
            row_heights.append(synthetic_height)
            continue
        bbox = (
            getattr(raw_rows[source_row], "bbox", None)
            if source_row is not None and source_row < len(raw_rows)
            else None
        )
        size = _raw_bbox_size(bbox)
        row_heights.append(size[1] if size is not None else max(box.height, 1.0) / n_rows)
    return Table(
        rows=n_rows,
        cols=n_cols,
        cells=tuple(cells),
        provenance=Provenance(
            page=0,
            box=box,
            source=Source.TEXT_LAYER,
            evidence=provenance_evidence,
            confidence=provenance_confidence,
        ),
        header_rows=header_rows,
        column_widths=tuple(column_widths),
        row_heights=tuple(row_heights),
    )


def _raw_tables(page: Any) -> list[tuple[Box, Any]]:
    try:
        tables = page.find_tables().tables
    except Exception:
        return []
    result: list[tuple[Box, Any]] = []
    for table in tables:
        bbox = getattr(table, "bbox", None)
        if not bbox or len(bbox) != 4:
            continue
        box = Box(*(float(v) for v in bbox))
        from .page_tables import is_chart_like_table

        # 先按图形特征粗筛，避免对每个正常表格都提前 extract()。
        if not is_chart_like_table(page, box, text_units=1):
            result.append((box, table))
            continue
        try:
            rows = table.extract()
        except Exception:
            rows = ()
        nonempty = sum(
            1 for row in rows for value in row if value is not None and str(value).strip()
        )
        if is_chart_like_table(page, box, text_units=nonempty):
            continue
        result.append((box, table))
    return result


def _drop_figure_internal_tables(regions: Sequence[Region]) -> list[Region]:
    """删除落在 FIGURE 区域内部的 TABLE 区域（散点图图例/坐标标签等）。"""
    figures = [region.box for region in regions if region.type is RegionType.FIGURE]
    if not figures:
        return list(regions)
    out: list[Region] = []
    for region in regions:
        if region.type is RegionType.TABLE and any(
            _overlap_ratio(region.box, figure) >= 0.5
            and _box_area(region.box) <= 0.2 * _box_area(figure)
            for figure in figures
        ):
            continue
        out.append(region)
    return out


def _sparse_table_fragment(block: Table) -> bool:
    total = block.rows * block.cols
    if total <= 0:
        return False
    filled = sum(1 for cell in block.cells if cell.text.strip())
    return filled / total <= 0.85


def _table_exclude_boxes(
    regions: Sequence[Region], *, include_tables: bool = True
) -> tuple[Box, ...]:
    """页面级表格发现需避开的版面区域：已有表格、图、题注。"""
    excluded: list[Box] = []
    for region in regions:
        if region.type is RegionType.TABLE and isinstance(region.block, Table):
            if include_tables or not _sparse_table_fragment(region.block):
                excluded.append(region.box)
        elif region.type in (
            RegionType.FIGURE,
            RegionType.CAPTION,
        ):
            # 图内标签（坐标轴刻度、图例、子图时间标记）和图注长句在按词块
            # 聚类时也可能排成多行多列，不能再次当作表格输入结构模型。
            excluded.append(region.box)
    return tuple(excluded)


def _iou(box: Box, other: Box) -> float:
    union = _box_area(box) + _box_area(other) - _intersection_area(box, other)
    if union <= 0:
        return 0.0
    return _intersection_area(box, other) / union


def _box_of_line(line: Any) -> Box | None:
    box = line.box
    if box is None:
        return None
    return Box(min(box.x0, box.x1), min(box.y0, box.y1), max(box.x0, box.x1), max(box.y0, box.y1))


def _cluster_rows(fragments: Sequence[tuple[Box, str]]) -> list[list[tuple[Box, str]]]:
    """按纵向重叠把文字片段聚成表格行（同一行的片段基线相近、上下有重叠）。"""
    ordered = sorted(fragments, key=lambda pair: ((pair[0].y0 + pair[0].y1) / 2, pair[0].x0))
    rows: list[list[tuple[Box, str]]] = []
    row_span: list[tuple[float, float]] = []
    for box, text in ordered:
        if rows:
            y0, y1 = row_span[-1]
            overlap = min(box.y1, y1) - max(box.y0, y0)
            shorter = max(1e-6, min(box.height, y1 - y0))
            if overlap / shorter >= 0.5:
                rows[-1].append((box, text))
                row_span[-1] = (min(y0, box.y0), max(y1, box.y1))
                continue
        rows.append([(box, text)])
        row_span.append((box.y0, box.y1))
    return rows


def _merge_continuation_rows(
    rows: Sequence[Sequence[tuple[Box, str]]],
    region_left: float,
    region_width: float,
) -> list[list[tuple[Box, str]]]:
    """把同一单元格内换行的续行并回上一逻辑行。

    只吸收非首列、非跨列的单片段续行，且必须水平落在上一行某个较长
    （>=18 字符）的单元格内，避免把表内小节标签或稀疏数据行误并。
    """
    merged: list[list[tuple[Box, str]]] = []
    for row in rows:
        ordered = sorted(row, key=lambda pair: pair[0].x0)
        if len(ordered) == 1 and merged:
            box, text = ordered[0]
            if box.width > 0.5 * region_width or box.x0 <= region_left + 0.5 * region_width:
                merged.append(ordered)
                continue
            target_index = -1
            best_overlap = 0.0
            for index, (prev_box, prev_text) in enumerate(merged[-1]):
                overlap = min(box.x1, prev_box.x1) - max(box.x0, prev_box.x0)
                if overlap <= 0 or len(prev_text.strip()) < 18:
                    continue
                ratio = overlap / max(min(box.width, prev_box.width), 1e-6)
                if ratio > best_overlap:
                    best_overlap, target_index = ratio, index
            if target_index >= 0 and best_overlap >= 0.5:
                prev_box, prev_text = merged[-1][target_index]
                combined = (
                    Box(
                        min(prev_box.x0, box.x0),
                        min(prev_box.y0, box.y0),
                        max(prev_box.x1, box.x1),
                        max(prev_box.y1, box.y1),
                    ),
                    f"{prev_text.rstrip()} {text.strip()}",
                )
                merged[-1][target_index] = combined
                continue
        merged.append(ordered)
    return merged


def table_from_region_lines(region: Region, page_index: int) -> Table | None:
    """无框线表格（三线表等）的网格重建：`find_tables` 漏检、但版面判为表格的区域。

    - 行：按纵向重叠把文字行聚成行（同一行的多个单元格是同一基线上的多个行片段）；
    - 列：逐行把片段配到已有列（横向重叠 ≥ 片段宽一半，或中心落在已有列中心附近），
      配不上就新开一列；同一行两个片段绝不并进同一格；
    - 超过区域宽一半的整行文字（表内说明/脚注）按跨列单元格放在首列；
    - 有效网格要求 ≥2 行且 ≥2 列，否则返回 None（键值型无框表单仍按段落输出）。
    """
    fragments: list[tuple[Box, str]] = []
    for line in region.lines:
        box = _box_of_line(line)
        text = line.text.strip()
        if box is None or not text:
            continue
        fragments.append((box, text))
    if len(fragments) < 4:
        return None
    rows = _cluster_rows(fragments)
    region_width = max(region.box.width, 1.0)
    rows = _merge_continuation_rows(rows, region.box.x0, region_width)
    if len(rows) < 2:
        return None
    # 每个列槽记录 [min_x0, max_x1]；初始为空，逐行在线匹配。
    columns: list[list[float]] = []
    assignments: list[tuple[int, int, str, int, int]] = []  # (row, col, text, row_span, col_span)
    spanning: list[tuple[int, str]] = []
    for row_index, row in enumerate(rows):
        used: set[int] = set()
        for box, text in sorted(row, key=lambda pair: pair[0].x0):
            if box.width > 0.5 * region_width:
                spanning.append((row_index, text))
                continue
            best = -1
            best_score = 0.0
            for col_index, (col_x0, col_x1) in enumerate(columns):
                if col_index in used:
                    continue
                overlap = min(box.x1, col_x1) - max(box.x0, col_x0)
                if overlap <= 0:
                    continue
                ratio = overlap / max(box.width, 1e-6)
                col_center = (col_x0 + col_x1) / 2
                center = (box.x0 + box.x1) / 2
                near_center = abs(center - col_center) <= max(4.0, 0.25 * (col_x1 - col_x0))
                # 表头列宽可能远窄于表体长文本（如 Editorial objective 只有 78pt，
                # 而描述列正文 180pt 且与表头左缘对齐）；仅同左缘扩展时复用该列，
                # 不按较窄宽度归一化，避免把相邻的窄列（公式符号列）误并。
                same_left = abs(box.x0 - col_x0) <= 1.0
                if ratio >= 0.5 or near_center or same_left:
                    score = ratio + (0.01 if near_center else 0.0) + (0.02 if same_left else 0.0)
                    if score > best_score:
                        best_score, best = score, col_index
            if best < 0:
                columns.append([box.x0, box.x1])
                best = len(columns) - 1
            else:
                columns[best][0] = min(columns[best][0], box.x0)
                columns[best][1] = max(columns[best][1], box.x1)
            used.add(best)
            assignments.append((row_index, best, text, 1, 1))
    n_rows = len(rows)
    n_cols = len(columns)
    if n_cols < 2:
        return None
    # 按列中心从左到右重排列表头索引，保证 Markdown/HTML 的列序与阅读顺序一致。
    order = sorted(range(n_cols), key=lambda index: (columns[index][0] + columns[index][1]) / 2)
    remap = {old: new for new, old in enumerate(order)}
    cells: list[Cell] = []
    for row_index, col_index, text, row_span, col_span in assignments:
        cells.append(
            Cell(
                text=text, row=row_index, col=remap[col_index], row_span=row_span, col_span=col_span
            )
        )
    for row_index, text in spanning:
        cells.append(Cell(text=text, row=row_index, col=0, row_span=1, col_span=n_cols))
    cells.sort(key=lambda cell: (cell.row, cell.col))
    ordered_columns = [columns[index] for index in order]
    box = region.box
    boundaries = [box.x0]
    for left_col, right_col in zip(ordered_columns, ordered_columns[1:], strict=False):
        boundaries.append((left_col[1] + right_col[0]) / 2)
    boundaries.append(box.x1)
    column_widths = tuple(max(boundaries[i + 1] - boundaries[i], 1.0) for i in range(n_cols))
    row_heights = tuple(
        max(
            max(b.y1 for b, _ in row) - min(b.y0 for b, _ in row),
            1.0,
        )
        for row in rows
    )
    return Table(
        rows=n_rows,
        cols=n_cols,
        cells=tuple(cells),
        provenance=Provenance(
            page=page_index,
            box=region.box,
            source=Source.TEXT_LAYER,
            evidence=region.evidence,
            confidence=region.confidence,
        ),
        header_rows=0,
        column_widths=column_widths,
        row_heights=row_heights,
    )


def _fill_tables(
    regions: Sequence[Region],
    raw_tables: Sequence[tuple[Box, Any]],
    page_index: int,
    page_obj: Any = None,
) -> list[Region]:
    used: set[int] = set()
    out: list[Region] = []
    for region in regions:
        if region.type is not RegionType.TABLE or region.block is not None:
            out.append(region)
            continue
        best_index = -1
        best_ratio = 0.0
        for index, (box, _table) in enumerate(raw_tables):
            if index in used:
                continue
            ratio = _iou(region.box, box)
            if ratio > best_ratio:
                best_ratio, best_index = ratio, index
        block: Table | None = None
        if best_index >= 0 and best_ratio >= 0.5:
            box, raw = raw_tables[best_index]
            block = _table_from_raw(raw, box, region.evidence, region.confidence)
            if block is not None:
                used.add(best_index)
                block = replace(block, provenance=replace(block.provenance, page=page_index))
                if page_obj is not None:
                    from .page_tables import refine_with_geometry

                    block = refine_with_geometry(page_obj, block, region.box)
        if block is None:
            # find_tables 漏检（三线表等无竖线表格）：用版面区域里的源行几何重建网格。
            block = table_from_region_lines(region, page_index)
            if block is not None and page_obj is not None:
                from .page_tables import refine_with_geometry

                block = refine_with_geometry(page_obj, block, region.box)
        if block is not None:
            from .page_tables import (
                is_diagram_like_table,
                is_formula_like_table,
                is_prose_like_table,
                is_sparse_layout_table,
            )

            if (
                is_prose_like_table(block)
                or is_sparse_layout_table(block)
                or is_diagram_like_table(block)
            ) and region.lines:
                out.append(replace(region, type=RegionType.BODY))
                continue
            if is_formula_like_table(block):
                out.append(replace(region, type=RegionType.FORMULA))
                continue
        out.append(replace(region, block=block) if block is not None else region)
    return out


def _fill_figures(
    regions: Sequence[Region],
    images: Sequence[dict[str, Any]],
    page_index: int,
    source: Source,
) -> list[Region]:
    """把落在图区域内的内嵌位图逐一变成 `Figure` 块；同一区域多张图各占一个区域。"""
    assigned: set[int] = set()
    out: list[Region] = []
    for region in regions:
        if region.type is not RegionType.FIGURE or region.block is not None:
            out.append(region)
            continue
        matched: list[tuple[Box, dict[str, Any]]] = []
        for index, element in enumerate(images):
            if index in assigned:
                continue
            try:
                x0, y0, x1, y1 = (float(value) for value in element["bbox"])
            except (KeyError, TypeError, ValueError):
                continue
            box = Box(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
            center_x = (box.x0 + box.x1) / 2
            center_y = (box.y0 + box.y1) / 2
            inside = (
                region.box.x0 - 2.0 <= center_x <= region.box.x1 + 2.0
                and region.box.y0 - 2.0 <= center_y <= region.box.y1 + 2.0
            )
            if inside or _overlap_ratio(box, region.box) >= 0.5:
                matched.append((box, element))
                assigned.add(index)
        if not matched:
            out.append(region)
            continue
        matched.sort(key=lambda pair: (pair[0].y0, pair[0].x0))
        for box, element in matched:
            image = element.get("image") or {}
            src = image.get("src")
            if not src:
                continue
            figure = Figure(
                image_ref=str(src),
                provenance=Provenance(
                    page=page_index,
                    box=box,
                    source=source,
                    evidence=region.evidence,
                    confidence=region.confidence,
                ),
            )
            out.append(
                Region(
                    type=RegionType.FIGURE,
                    box=region.box,
                    evidence=region.evidence,
                    confidence=region.confidence,
                    block=figure,
                    reasons=region.reasons,
                    lines=region.lines,
                )
            )
    return out


_CAPTION_TABLE_RE = re.compile(
    r"^\s*(?:(?:续|续\s*)?表\s*(?:\d|[一二三四五六七八九十]|[A-Za-z]|$)|"
    r"(?:continued\s+)?table\s*(?:\d|[ivxlcdm]+\b|$))",
    re.IGNORECASE,
)
_CAPTION_FIGURE_RE = re.compile(
    r"^\s*(?:图\s*(?:\d|[一二三四五六七八九十]|[A-Za-z]|$)|"
    r"(?:figure|fig\.?)\s*(?:\d|[ivxlcdm]+\b|$))",
    re.IGNORECASE,
)


def _caption_target_type(text: str) -> type[Table] | type[Figure] | None:
    """按题注前缀判断应配对的对象类型；无法判断时返回 None（不限类型）。"""
    if _CAPTION_TABLE_RE.match(text):
        return Table
    if _CAPTION_FIGURE_RE.match(text):
        return Figure
    return None


def _attach_captions(regions: list[Region], page_index: int, source: Source) -> list[Region]:
    """把独立成区的题注就近挂到表格/图片块上；挂不上的变成题注段落。"""
    result = list(regions)
    consumed: set[int] = set()
    for index, region in enumerate(regions):
        if region.type is not RegionType.CAPTION:
            continue
        text = " ".join(line.text.strip() for line in region.lines if line.text.strip()).strip()
        if not text:
            consumed.add(index)
            continue
        expected_target = _caption_target_type(text)
        best_target = -1
        best_gap = _CAPTION_MAX_GAP + 1.0
        best_above = True
        for target_index, target in enumerate(result):
            if target_index == index or target_index in consumed:
                continue
            if not isinstance(target.block, (Table, Figure)):
                continue
            if expected_target is not None and not isinstance(target.block, expected_target):
                continue
            if target.block.caption is not None:
                continue
            overlap = min(region.box.x1, target.box.x1) - max(region.box.x0, target.box.x0)
            narrower = min(region.box.width, target.box.width)
            if narrower <= 0 or overlap / narrower < _CAPTION_MIN_X_OVERLAP:
                continue
            gap_above = target.box.y0 - region.box.y1
            gap_below = region.box.y0 - target.box.y1
            if -2.0 <= gap_above <= _CAPTION_MAX_GAP and gap_above < best_gap:
                best_gap, best_target, best_above = gap_above, target_index, True
            elif -2.0 <= gap_below <= _CAPTION_MAX_GAP and gap_below < best_gap:
                best_gap, best_target, best_above = gap_below, target_index, False
        if best_target < 0:
            paragraph = lines_to_paragraph(
                list(region.lines), page=page_index, role=ParagraphRole.CAPTION
            )
            result[index] = replace(
                region,
                block=replace(paragraph, provenance=replace(paragraph.provenance, source=source)),
            )
            continue
        target = result[best_target]
        if isinstance(target.block, Table):
            paragraph = lines_to_paragraph(
                list(region.lines), page=page_index, role=ParagraphRole.CAPTION
            )
            titled = replace(target.block, caption=paragraph)
            result[best_target] = replace(target, block=titled)
        elif isinstance(target.block, Figure):
            captioned = replace(target.block, caption=Caption(text=text, above=best_above))
            result[best_target] = replace(target, block=captioned)
        consumed.add(index)
    return [region for position, region in enumerate(result) if position not in consumed]


def _fill_formulas(regions: Sequence[Region], page_index: int, source: Source) -> list[Region]:
    out: list[Region] = []
    for region in regions:
        if region.type is not RegionType.FORMULA or region.block is not None or not region.lines:
            out.append(region)
            continue
        text = "\n".join(line.text.strip() for line in region.lines if line.text.strip())
        if not text:
            out.append(region)
            continue
        out.append(
            replace(
                region,
                block=Formula(
                    text=text,
                    provenance=Provenance(
                        page=page_index,
                        box=region.box,
                        source=source,
                        evidence=region.evidence,
                        confidence=region.confidence,
                    ),
                    display=True,
                ),
            )
        )
    return out


def assemble_document_model(
    pdf_path: str | Path,
    *,
    ocr_pages: Mapping[int, Any] | None = None,
    raw_toc: Sequence[Any] | None = None,
    include_images: bool = True,
) -> DocumentModel:
    """把整份 PDF 组装成语义文档模型（版面 → 标题/列表 → 表格/图片/题注/公式块）。"""
    from ..converters.pdf_images import page_image_elements

    path = Path(pdf_path)
    layout = build_document_layout(path, ocr_pages=ocr_pages, relaxed_columns=True)
    pymupdf = load_pymupdf()
    document = pymupdf.open(str(path))
    try:
        toc = raw_toc if raw_toc is not None else (document.get_toc(simple=False) or ())
        model = classify_document_headings_lists(
            layout, raw_toc=outline_items_from_toc(toc), relaxed_sparse_title=True
        )
        pages: list[Page] = []
        for page in model.pages:
            source = Source.OCR if (ocr_pages and page.index in ocr_pages) else Source.TEXT_LAYER
            regions = _drop_figure_internal_tables(page.regions)
            page_obj: Any = None
            if any(region.type is RegionType.TABLE for region in regions):
                try:
                    page_obj = document[page.index]
                except Exception:
                    page_obj = None
                if source is Source.OCR:
                    # OCR 页的文本层可能是乱码（字体编码缺失/错映射）；几何取 PyMuPDF 表格，
                    # 文字一律用版面区域里的 OCR 行重建，避免表格单元格回填成乱码。
                    regions = _fill_tables(regions, (), page.index)
                elif page_obj is not None:
                    regions = _fill_tables(regions, _raw_tables(page_obj), page.index, page_obj)
            if source is not Source.OCR:
                if page_obj is None:
                    try:
                        page_obj = document[page.index]
                    except Exception:
                        page_obj = None
                if page_obj is not None:
                    from .page_tables import detect_page_tables, replace_with_page_tables

                    discoveries = detect_page_tables(
                        page_obj,
                        page.width,
                        page.height,
                        page.index,
                        exclude_boxes=list(_table_exclude_boxes(regions, include_tables=False)),
                        table_boxes=[
                            region.box
                            for region in regions
                            if region.type is RegionType.TABLE
                            and isinstance(region.block, Table)
                            and _sparse_table_fragment(region.block)
                        ],
                    )
                    regions = replace_with_page_tables(regions, discoveries)
            if include_images and any(
                region.type is RegionType.FIGURE and region.block is None for region in regions
            ):
                if page_obj is None:
                    try:
                        page_obj = document[page.index]
                    except Exception:
                        page_obj = None
                if page_obj is not None:
                    regions = _fill_figures(
                        regions, page_image_elements(page_obj), page.index, source
                    )
            regions = _fill_formulas(regions, page.index, source)
            from .footnotes import attach_footnotes

            regions = attach_footnotes(regions, page.index)
            regions = _attach_captions(regions, page.index, source)
            pages.append(replace(page, regions=tuple(regions)))
        return replace(model, pages=tuple(pages))
    finally:
        document.close()
