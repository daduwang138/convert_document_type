"""CSV/TSV 导出公式注入防护：字符串中和、数值保持原样。"""

from __future__ import annotations

import csv
import json

from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.data import JsonToCsvConverter
from convert_tool.infrastructure.converters.spreadsheet import SpreadsheetToCsvConverter
from convert_tool.infrastructure.csv_safety import csv_cell, neutralize_text


def _context(source, target, source_format: str, target_format: str) -> ConversionContext:
    return ConversionContext(
        ConversionKey(FileFormat(source_format), FileFormat(target_format)), source, target
    )


def test_csv_helpers_neutralize_only_text_cells():
    assert neutralize_text("=1+1") == "'=1+1"
    assert neutralize_text("+86") == "'+86"
    assert neutralize_text("正常文本") == "正常文本"
    assert csv_cell(-5) == -5
    assert csv_cell(3.5) == 3.5
    assert csv_cell("=cmd") == "'=cmd"
    assert csv_cell(None) == ""


def test_json_to_csv_neutralizes_formula_strings(tmp_path):
    source = tmp_path / "data.json"
    source.write_text(
        json.dumps([{"text": "=1+1", "phone": "+86 123", "num": -5, "safe": "ok"}]),
        encoding="utf-8",
    )
    target = tmp_path / "out.csv"

    JsonToCsvConverter().convert(_context(source, target, "json", "csv"))

    rows = list(csv.reader(target.read_text(encoding="utf-8-sig").splitlines()))
    assert rows[0] == ["text", "phone", "num", "safe"]
    assert rows[1] == ["'=1+1", "'+86 123", "-5", "ok"]


def test_spreadsheet_to_csv_neutralizes_formula_strings(tmp_path):
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet["A1"] = "=1+1"
    sheet["A1"].data_type = "s"
    sheet["B1"] = "@SUM(A1)"
    sheet["B1"].data_type = "s"
    sheet["C1"] = -5
    sheet["D1"] = "text"
    source = tmp_path / "sheet.xlsx"
    workbook.save(source)

    target = tmp_path / "out.csv"
    SpreadsheetToCsvConverter().convert(_context(source, target, "xlsx", "csv"))

    rows = list(csv.reader(target.read_text(encoding="utf-8-sig").splitlines()))
    assert rows[0] == ["'=1+1", "'@SUM(A1)", "-5", "text"]


def test_spreadsheet_xml_rejects_unknown_mode():
    import pytest

    from convert_tool.infrastructure.converters.spreadsheet_xml import SpreadsheetToXmlConverter

    with pytest.raises(ValueError, match="模式"):
        SpreadsheetToXmlConverter("bogus")
