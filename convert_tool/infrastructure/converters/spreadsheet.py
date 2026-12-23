from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from convert_tool.domain.exceptions import ConversionError
from convert_tool.infrastructure.csv_safety import csv_cell

from .contracts import ConversionContext
from .data import append_xlsx_row
from .input_guard import load_spreadsheet


def _iter_rows(path: Path):
    """流式读取活动工作表：只保留当前行，避免大表一次物化进内存。"""
    workbook = load_spreadsheet(path, read_only=True, data_only=True)
    try:
        for row in workbook.active.iter_rows(values_only=True):
            yield [csv_cell(value) for value in row]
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
            for row in _iter_rows(context.source_path):
                context.abort_if_requested()
                writer.writerow(row)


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
        workbook = Workbook()
        sheet = workbook.active
        try:
            with context.source_path.open("r", newline="", encoding="utf-8-sig") as stream:
                for row in csv.reader(stream, delimiter=delimiter):
                    context.abort_if_requested()
                    append_xlsx_row(sheet, row)
        except UnicodeDecodeError as error:
            raise ConversionError(
                "CSV/TSV 文件不是有效的 UTF-8 编码，请转换为 UTF-8 后重试"
            ) from error
        except (csv.Error, OSError) as error:
            raise ConversionError(f"CSV/TSV 解析失败: {error}") from error
        workbook.save(context.target_path)
