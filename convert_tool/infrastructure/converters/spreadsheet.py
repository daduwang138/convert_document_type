from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from .contracts import ConversionContext


def _read_rows(path: Path) -> list[list[Any]]:
    from openpyxl import load_workbook

    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        return [list(row) for row in workbook.active.iter_rows(values_only=True)]
    finally:
        workbook.close()


class SpreadsheetToCsvConverter:
    def convert(self, context: ConversionContext) -> None:
        with context.target_path.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.writer(stream)
            for row in _read_rows(context.source_path):
                writer.writerow(["" if value is None else value for value in row])


class SpreadsheetToJsonConverter:
    def convert(self, context: ConversionContext) -> None:
        rows = _read_rows(context.source_path)
        context.target_path.write_text(
            json.dumps(rows, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )


class CsvToXlsxConverter:
    def convert(self, context: ConversionContext) -> None:
        from openpyxl import Workbook

        with context.source_path.open("r", newline="", encoding="utf-8-sig") as stream:
            rows = list(csv.reader(stream))

        workbook = Workbook()
        sheet = workbook.active
        for row in rows:
            sheet.append(row)
            for cell in sheet[sheet.max_row]:
                if cell.data_type == "f" and isinstance(cell.value, str):
                    cell.data_type = "s"
        workbook.save(context.target_path)
