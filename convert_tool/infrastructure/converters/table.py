from __future__ import annotations

import re
from dataclasses import dataclass, replace

from convert_tool.domain.exceptions import ConversionError

from .contracts import ConversionContext
from .input_guard import guard_pdf
from .pdf import _pymupdf

_DETECTION_ERRORS = (AttributeError, RuntimeError, ValueError, TypeError)


@dataclass(frozen=True)
class TableData:
    """一张表的值矩阵与合并区（0 基闭区间 r0,c0,r1,c1）。"""

    values: list[list[str]]
    merges: tuple[tuple[int, int, int, int], ...] = ()
    nested: bool = False


def _normalise(rows) -> list[list[str]]:
    normalised = [["" if cell is None else str(cell) for cell in row] for row in rows]
    return [row for row in normalised if any(cell.strip() for cell in row)]


def _extract_table(table) -> TableData | None:
    """保留 extract() 的 None 掩码，推断横向/纵向合并区域。

    线框策略把被合并覆盖的格返回 None；文本对齐策略返回空串，因此不会产生
    误判的合并区。整行全空的行会被剔除，合并坐标随剔除后的行号计算。
    """
    raw = table.extract()
    if not raw:
        return None
    width = max((len(row) for row in raw), default=0)
    if width == 0:
        return None

    values: list[list[str]] = []
    mask: list[list[bool]] = []
    for row in raw:
        cells = [
            "" if (column >= len(row) or row[column] is None) else str(row[column])
            for column in range(width)
        ]
        if not any(cell.strip() for cell in cells):
            continue
        values.append(cells)
        mask.append([column >= len(row) or row[column] is None for column in range(width)])
    if not values:
        return None

    height = len(values)
    used = [[False] * width for _ in range(height)]
    merges: list[tuple[int, int, int, int]] = []
    for r in range(height):
        for c in range(width):
            if used[r][c] or mask[r][c]:
                continue
            end_c = c
            while end_c + 1 < width and mask[r][end_c + 1] and not used[r][end_c + 1]:
                end_c += 1
            end_r = r
            while end_r + 1 < height and all(
                mask[end_r + 1][cc] and not used[end_r + 1][cc] for cc in range(c, end_c + 1)
            ):
                end_r += 1
            if end_r > r or end_c > c:
                merges.append((r, c, end_r, end_c))
                for rr in range(r, end_r + 1):
                    for cc in range(c, end_c + 1):
                        used[rr][cc] = True
    return TableData(values=values, merges=tuple(merges))


def _bbox_of(table):
    try:
        return tuple(float(value) for value in table.bbox)
    except (AttributeError, TypeError, ValueError):
        return None


def _contains(outer, inner) -> bool:
    """按外层尺寸取相对容差，避免浮点 bbox 与不同渲染倍率下的边界抖动。"""
    tolerance = 1.0 + 0.005 * max(outer[2] - outer[0], outer[3] - outer[1])
    return (
        outer[0] <= inner[0] + tolerance
        and outer[1] <= inner[1] + tolerance
        and outer[2] >= inner[2] - tolerance
        and outer[3] >= inner[3] - tolerance
    )


def _area(bbox) -> float:
    return (bbox[2] - bbox[0]) * (bbox[3] - bbox[1])


def _flatten(data: TableData) -> str:
    return " ".join(" ".join(cell for cell in row if cell) for row in data.values)


def _tokens(text: str) -> tuple[str, ...]:
    """只比较字母数字 token，忽略空白、换行与标点差异。"""
    return tuple(re.findall(r"[A-Za-z0-9]+", text))


def _mark_placeholder(parent: TableData, nested: TableData) -> TableData:
    """父表中被压扁的内嵌文本替换为引用，避免与独立 sheet 重复。"""
    signature = _tokens(_flatten(nested))
    if not signature:
        return parent
    values = [
        ["【内嵌表格，已在独立工作表还原】" if _tokens(cell) == signature else cell for cell in row]
        for row in parent.values
    ]
    return replace(parent, values=values)


def _detect_tables(page) -> list[TableData]:
    """先按线框检测，无结果时回退到文本对齐策略（无线框表格）。

    同页内用 bbox 包含关系识别嵌套表：内层表标 `nested=True`，外层表中被
    PyMuPDF 压成单个单元格的内嵌文本替换为引用，避免数据重复。
    """
    for kwargs in ({}, {"strategy": "text"}):
        try:
            finder = page.find_tables(**kwargs)
            extracted: list[tuple[TableData, tuple | None]] = []
            for table in finder.tables:
                data = _extract_table(table)
                if data is not None and data.values:
                    extracted.append((data, _bbox_of(table)))
        except _DETECTION_ERRORS:
            continue
        if not extracted:
            continue
        results = [data for data, _ in extracted]
        bboxes = [bbox for _, bbox in extracted]
        for index, (data, bbox) in enumerate(extracted):
            if bbox is None:
                continue
            parents = [
                other
                for other, outer in enumerate(bboxes)
                if other != index and outer is not None and outer != bbox and _contains(outer, bbox)
            ]
            if not parents:
                continue
            results[index] = replace(data, nested=True)
            parent_index = min(parents, key=lambda item: _area(bboxes[item]))
            results[parent_index] = _mark_placeholder(results[parent_index], data)
        return results
    return []


def _row_signature(row: list[str]) -> tuple[str, ...]:
    return tuple(cell.strip().lower() for cell in row)


def _merge_cross_page_table_data(
    tables: list[tuple[int, TableData]],
) -> list[TableData]:
    """相邻页且重复表头、列数一致的表格合并，合并区随行号偏移。"""
    merged: list[TableData] = []
    last_page: int | None = None
    for page_index, data in tables:
        if not data.values:
            continue
        previous = merged[-1] if merged else None
        if (
            previous is not None
            and last_page is not None
            and page_index == last_page + 1
            and len(previous.values[0]) == len(data.values[0])
            and _row_signature(previous.values[0]) == _row_signature(data.values[0])
            and previous.nested == data.nested
            and len(data.values) > 1
        ):
            offset = len(previous.values) - 1
            shifted = tuple(
                (r0 + offset, c0, r1 + offset, c1) for r0, c0, r1, c1 in data.merges if r0 > 0
            )
            merged[-1] = TableData(
                values=previous.values + data.values[1:],
                merges=previous.merges + shifted,
                nested=previous.nested,
            )
        else:
            merged.append(data)
        last_page = page_index
    return merged


def _merge_cross_page_tables(
    tables: list[tuple[int, list[list[str]]]],
) -> list[list[list[str]]]:
    """纯值矩阵便捷接口，供不需要合并区的调用方与契约测试使用。"""
    return [
        table.values
        for table in _merge_cross_page_table_data(
            [(page_index, TableData(values=rows)) for page_index, rows in tables]
        )
    ]


def _page_has_text(page) -> bool:
    try:
        return any(char.isalnum() or "\u4e00" <= char <= "\u9fff" for char in page.get_text("text"))
    except _DETECTION_ERRORS:
        return False


def _ocr_page_tables(page, page_index: int, context: ConversionContext, engine) -> list[TableData]:
    """无文本层页做 OCR 表格重建（框线网格/投影/结构模型与 Word 链路共用）。

    扫描件 PDF 既没有文本也没有矢量线框，PyMuPDF 的 find_tables 必然为空；
    按 200 dpi 渲染后交给 OCR 与 :func:`build_table_with_image`，把矩阵与合并区
    原样写成工作表。带文本层的 PDF 不走这里，保持原有 PyMuPDF 表格提取结果。
    """
    from convert_tool.infrastructure.ocr.engines import render_page
    from convert_tool.infrastructure.ocr.text_normalize import normalize_decimal_reads
    from convert_tool.infrastructure.tables.image_table import CellText, build_table_with_image
    from convert_tool.infrastructure.tables.pdf_rerender import make_renderers

    from .scanned_table import TABLE_RENDER_ZOOM, has_box_recognition

    if not has_box_recognition(engine):
        return []
    image = render_page(context.source_path, page_index, TABLE_RENDER_ZOOM)
    rerender = None
    page_image = None
    try:
        rerender, page_image = make_renderers(page, TABLE_RENDER_ZOOM)
    except Exception:  # noqa: BLE001 - 单页重渲失败就退回整页位图
        pass
    boxes = getattr(engine, "recognize_image_boxes")(image)  # noqa: B009 - 可选方法不在协议中
    cells = [
        CellText(normalize_decimal_reads(box.text), box.bbox)
        for box in boxes
        if box.bbox is not None and box.text.strip()
    ]
    matrix, merges = build_table_with_image(image, cells, engine, rerender, page_image)
    if not matrix:
        return []
    return [TableData(values=matrix, merges=tuple(merges))]


class PdfToXlsxConverter:
    def __init__(self, ocr_engine=None) -> None:
        self._ocr_engine = ocr_engine

    @guard_pdf
    def convert(self, context: ConversionContext) -> None:
        from openpyxl import Workbook

        document = _pymupdf().open(context.source_path)
        tables: list[tuple[int, TableData]] = []
        engine = self._ocr_engine
        try:
            for page_index in range(document.page_count):
                context.abort_if_requested()
                page = document[page_index]
                native = _detect_tables(page)
                if native:
                    for table in native:
                        tables.append((page_index, table))
                    continue
                if _page_has_text(page):
                    continue
                if engine is None:
                    try:
                        from ..ocr.factory import build_runtime_ocr_engine

                        engine = build_runtime_ocr_engine()
                    except Exception:  # noqa: BLE001 - OCR 运行环境缺失时保留原始提示
                        engine = None
                if engine is None:
                    continue
                for table in _ocr_page_tables(page, page_index, context, engine):
                    tables.append((page_index, table))
        finally:
            document.close()

        if not tables:
            raise ConversionError(
                "未在 PDF 中检测到可提取的线框表格或对齐文本表格；扫描件需先进行 OCR"
            )

        workbook = Workbook()
        workbook.remove(workbook.active)
        for number, table in enumerate(_merge_cross_page_table_data(tables), start=1):
            title = f"表{number}_内嵌" if table.nested else f"表{number}"
            sheet = workbook.create_sheet(title=title[:31])
            for row in table.values:
                sheet.append(row)
                for cell in sheet[sheet.max_row]:
                    if cell.data_type == "f" and isinstance(cell.value, str):
                        cell.data_type = "s"
            for r0, c0, r1, c1 in table.merges:
                if r1 < len(table.values) and c1 < len(table.values[0]):
                    sheet.merge_cells(
                        start_row=r0 + 1,
                        start_column=c0 + 1,
                        end_row=r1 + 1,
                        end_column=c1 + 1,
                    )
        workbook.save(context.target_path)
