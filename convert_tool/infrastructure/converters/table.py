from __future__ import annotations

from convert_tool.domain.exceptions import ConversionError

from .contracts import ConversionContext
from .pdf import _pymupdf

_DETECTION_ERRORS = (AttributeError, RuntimeError, ValueError, TypeError)


def _normalise(rows) -> list[list[str]]:
    normalised = [
        ["" if cell is None else str(cell) for cell in row] for row in rows
    ]
    return [row for row in normalised if any(cell.strip() for cell in row)]


def _detect_tables(page) -> list[list[list[str]]]:
    """先按线框检测，无结果时回退到文本对齐策略（无线框表格）。"""
    for kwargs in ({}, {"strategy": "text"}):
        try:
            finder = page.find_tables(**kwargs)
            tables = [_normalise(table.extract()) for table in finder.tables]
        except _DETECTION_ERRORS:
            continue
        usable = [rows for rows in tables if rows]
        if usable:
            return usable
    return []


def _row_signature(row: list[str]) -> tuple[str, ...]:
    return tuple(cell.strip().lower() for cell in row)


def _merge_cross_page_tables(
    tables: list[tuple[int, list[list[str]]]],
) -> list[list[list[str]]]:
    """相邻页且重复表头、列数一致的表格合并为一张，去掉续页表头。"""
    merged: list[list[list[str]]] = []
    last_page: int | None = None
    for page_index, rows in tables:
        if not rows:
            continue
        if (
            merged
            and last_page is not None
            and page_index == last_page + 1
            and len(merged[-1][0]) == len(rows[0])
            and _row_signature(merged[-1][0]) == _row_signature(rows[0])
            and len(rows) > 1
        ):
            merged[-1].extend(rows[1:])
        else:
            merged.append([list(row) for row in rows])
        last_page = page_index
    return merged


class PdfToXlsxConverter:
    def convert(self, context: ConversionContext) -> None:
        from openpyxl import Workbook

        document = _pymupdf().open(context.source_path)
        tables: list[tuple[int, list[list[str]]]] = []
        try:
            for page_index in range(document.page_count):
                context.abort_if_requested()
                for rows in _detect_tables(document[page_index]):
                    tables.append((page_index, rows))
        finally:
            document.close()

        if not tables:
            raise ConversionError(
                "未在 PDF 中检测到可提取的线框表格或对齐文本表格；扫描件需先进行 OCR"
            )

        workbook = Workbook()
        workbook.remove(workbook.active)
        for number, rows in enumerate(_merge_cross_page_tables(tables), start=1):
            sheet = workbook.create_sheet(title=f"表{number}"[:31])
            for row in rows:
                sheet.append(row)
                for cell in sheet[sheet.max_row]:
                    if cell.data_type == "f" and isinstance(cell.value, str):
                        cell.data_type = "s"
        workbook.save(context.target_path)
