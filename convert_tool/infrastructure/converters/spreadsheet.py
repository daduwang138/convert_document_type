from __future__ import annotations

import csv
import json
from itertools import zip_longest
from pathlib import Path
from typing import Any

from convert_tool.domain.exceptions import ConversionError
from convert_tool.infrastructure.csv_safety import csv_cell

from .contracts import ConversionContext
from .data import append_xlsx_row
from .input_guard import load_spreadsheet


def _formula_text(value: Any) -> str | None:
    if isinstance(value, str) and value.startswith("="):
        return value
    text = getattr(value, "text", None)
    if isinstance(text, str) and text.startswith("="):
        return text
    return None


def _merge_formula_rows(value_rows, formula_rows):
    """缓存值优先；没有缓存值的公式单元格回退为公式文本，避免静默变空。"""
    for value_row, formula_row in zip_longest(value_rows, formula_rows, fillvalue=()):
        merged = list(value_row)
        if len(formula_row) > len(merged):
            merged.extend([None] * (len(formula_row) - len(merged)))
        for index, formula in enumerate(formula_row):
            if merged[index] is not None:
                continue
            text = _formula_text(formula)
            if text is not None:
                merged[index] = text
        yield tuple(merged)


def _iter_rows(path: Path):
    """流式读取活动工作表：只保留当前行，避免大表一次物化进内存。"""
    workbook = load_spreadsheet(path, read_only=True, data_only=True)
    formulas = None
    try:
        formulas = load_spreadsheet(path, read_only=True, data_only=False)
        value_sheet = workbook.active
        formula_sheet = (
            formulas[value_sheet.title]
            if value_sheet.title in formulas.sheetnames
            else formulas.active
        )
        for row in _merge_formula_rows(
            value_sheet.iter_rows(values_only=True),
            formula_sheet.iter_rows(values_only=True),
        ):
            yield [csv_cell(value) for value in row]
    finally:
        if formulas is not None:
            formulas.close()
        workbook.close()


def _read_sheets(path: Path) -> dict[str, list[list[Any]]]:
    """按工作表名读出全部行；多表工作簿导出 JSON 时不丢后面的表。"""
    workbook = load_spreadsheet(path, read_only=True, data_only=True)
    formulas = None
    try:
        formulas = load_spreadsheet(path, read_only=True, data_only=False)
        result: dict[str, list[list[Any]]] = {}
        for sheet in workbook.worksheets:
            formula_sheet = (
                formulas[sheet.title] if sheet.title in formulas.sheetnames else formulas.active
            )
            result[sheet.title] = [
                list(row)
                for row in _merge_formula_rows(
                    sheet.iter_rows(values_only=True),
                    formula_sheet.iter_rows(values_only=True),
                )
            ]
        return result
    finally:
        if formulas is not None:
            formulas.close()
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
