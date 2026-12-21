from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from convert_tool.infrastructure.csv_safety import csv_cell

from .contracts import ConversionContext
from .input_guard import load_spreadsheet
from .text import xml_compatible


def _read_rows(path: Path) -> list[list[Any]]:
    workbook = load_spreadsheet(path, read_only=True, data_only=True)
    try:
        return [list(row) for row in workbook.active.iter_rows(values_only=True)]
    finally:
        workbook.close()


def _read_sheets(path: Path) -> dict[str, list[list[Any]]]:
    """按工作表名读出全部行；多表工作簿导出 JSON 时不丢后面的表。"""
    workbook = load_spreadsheet(path, read_only=True, data_only=True)
    try:
        return {
            sheet.title: [list(row) for row in sheet.iter_rows(values_only=True)]
            for sheet in workbook.worksheets
        }
    finally:
        workbook.close()


class SpreadsheetToCsvConverter:
    """CSV/TSV 是单表格式：只导出活动工作表（多表工作簿请选 HTML/JSON 目标）。"""

    def convert(self, context: ConversionContext) -> None:
        delimiter = "\t" if context.key.target.value == "tsv" else ","
        with context.target_path.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.writer(stream, delimiter=delimiter)
            for row in _read_rows(context.source_path):
                writer.writerow([csv_cell(value) for value in row])


class SpreadsheetToJsonConverter:
    """单表工作簿输出二维数组；多表工作簿输出 `{表名: 二维数组}`，避免静默丢表。"""

    def convert(self, context: ConversionContext) -> None:
        sheets = _read_sheets(context.source_path)
        payload: Any = next(iter(sheets.values())) if len(sheets) == 1 else sheets
        context.target_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )


class CsvToXlsxConverter:
    def convert(self, context: ConversionContext) -> None:
        from openpyxl import Workbook

        delimiter = "\t" if context.key.source.value == "tsv" else ","
        with context.source_path.open("r", newline="", encoding="utf-8-sig") as stream:
            rows = list(csv.reader(stream, delimiter=delimiter))

        workbook = Workbook()
        sheet = workbook.active
        for row in rows:
            context.abort_if_requested()
            sheet.append([xml_compatible(cell) for cell in row])
            for cell in sheet[sheet.max_row]:
                if cell.data_type == "f" and isinstance(cell.value, str):
                    cell.data_type = "s"
        workbook.save(context.target_path)
