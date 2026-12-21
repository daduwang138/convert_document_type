"""Excel → XML：默认 SpreadsheetML 2003（Excel / WPS 双击可直接打开），另可选结构化 XML。

两种形态对应两类下游：
- `spreadsheetml`（默认）：`<?mso-application progid="Excel.Sheet"?>` + `Workbook/Worksheet/Table/Row/Cell`，
  保留 ssheet 名称、列宽与数字格式，拿来当"可被 Excel 直接读回去的 XML"用；
- `structure`：`<workbook><sheet name><row index><cell ref column>`，更适合喂程序/入库，
  单元格带类型（number/string/date/boolean）与合并标记。

和 `xlsx → html` 一样按**计算值**导出（`data_only=True`），不导出图表/条件格式。
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from .contracts import ConversionContext
from .input_guard import load_spreadsheet

_SS_NS = "urn:schemas-microsoft-com:office:spreadsheet"
_DEFAULT_WIDTH = "60"


def _cell_kind(value: object) -> str:
    if isinstance(value, bool):
        return "Boolean"
    if isinstance(value, (int, float)):
        return "Number"
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return "DateTime"
    return "String"


def _iso(value: object) -> str:
    if isinstance(value, dt.datetime):
        return value.strftime("%Y-%m-%dT%H:%M:%S")
    if isinstance(value, dt.date):
        return value.strftime("%Y-%m-%dT00:00:00")
    if isinstance(value, dt.time):
        return value.strftime("1899-12-31T%H:%M:%S")
    return str(value)


def _merged_origins(sheet) -> dict[tuple[int, int], tuple[int, int]]:
    spans: dict[tuple[int, int], tuple[int, int]] = {}
    for region in sheet.merged_cells.ranges:
        spans[(region.min_row, region.min_col)] = (
            region.max_row - region.min_row + 1,
            region.max_col - region.min_col + 1,
        )
    return spans


def spreadsheetml(path: Path) -> str:
    workbook = load_spreadsheet(path, data_only=True)
    try:
        sheets: list[str] = []
        for sheet in workbook.worksheets:
            spans = _merged_origins(sheet)
            rows: list[str] = []
            for row_index in range(1, max(sheet.max_row, 1) + 1):
                cells: list[str] = []
                for column_index in range(1, max(sheet.max_column, 1) + 1):
                    cell = sheet.cell(row=row_index, column=column_index)
                    if cell.value is None and (row_index, column_index) not in spans:
                        continue
                    attributes = [
                        f' ss:Index="{column_index}"',
                    ]
                    if (row_index, column_index) in spans:
                        rowspan, colspan = spans[(row_index, column_index)]
                        attributes.append(f' ss:MergeAcross="{colspan - 1}"')
                        attributes.append(f' ss:MergeDown="{rowspan - 1}"')
                    style = sheet.cell(row=row_index, column=column_index).number_format
                    if style and style != "General":
                        attributes.append(f' ss:Format="{escape(style)}"')
                    kind = _cell_kind(cell.value)
                    body = escape(_iso(cell.value)) if cell.value is not None else ""
                    cells.append(
                        f'<Cell{"".join(attributes)}><Data ss:Type="{kind}">{body}</Data></Cell>'
                    )
                if cells:
                    rows.append("<Row>" + "".join(cells) + "</Row>")
            name = escape(sheet.title)
            sheets.append(
                f'<Worksheet ss:Name="{name}"><Table>'
                + "".join(
                    f'<Column ss:Width="{_DEFAULT_WIDTH}"/>'
                    for _ in range(max(sheet.max_column, 1))
                )
                + "".join(rows)
                + "</Table></Worksheet>"
            )
    finally:
        workbook.close()

    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<?mso-application progid="Excel.Sheet"?>\n'
        f'<Workbook xmlns="{_SS_NS}" xmlns:ss="{_SS_NS}">' + "".join(sheets) + "</Workbook>\n"
    )


def structure_xml(path: Path) -> str:
    from openpyxl.utils import get_column_letter

    workbook = load_spreadsheet(path, data_only=True)
    try:
        root = ET.Element("workbook", {"source": path.name})
        for sheet in workbook.worksheets:
            sheet_element = ET.SubElement(
                root,
                "sheet",
                {
                    "name": sheet.title,
                    "rows": str(max(sheet.max_row, 0)),
                    "columns": str(max(sheet.max_column, 0)),
                },
            )
            spans = _merged_origins(sheet)
            for row_index in range(1, max(sheet.max_row, 1) + 1):
                row_element = ET.SubElement(sheet_element, "row", {"index": str(row_index)})
                for column_index in range(1, max(sheet.max_column, 1) + 1):
                    cell = sheet.cell(row=row_index, column=column_index)
                    if cell.value is None and (row_index, column_index) not in spans:
                        continue
                    attributes = {
                        "ref": f"{get_column_letter(column_index)}{row_index}",
                        "column": get_column_letter(column_index),
                    }
                    if (row_index, column_index) in spans:
                        rowspan, colspan = spans[(row_index, column_index)]
                        if rowspan > 1:
                            attributes["rowspan"] = str(rowspan)
                        if colspan > 1:
                            attributes["colspan"] = str(colspan)
                    if cell.value is None:
                        attributes["type"] = "empty"
                        ET.SubElement(row_element, "cell", attributes)
                        continue
                    attributes["type"] = _cell_kind(cell.value).lower()
                    cell_element = ET.SubElement(row_element, "cell", attributes)
                    cell_element.text = _iso(cell.value)
    finally:
        workbook.close()

    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


class SpreadsheetToXmlConverter:
    def __init__(self, mode: str = "spreadsheetml") -> None:
        normalized = str(mode).strip().lower()
        if normalized not in ("spreadsheetml", "structure"):
            raise ValueError(f"Excel → XML 模式只能是 spreadsheetml / structure，收到 {mode!r}")
        self._mode = normalized

    def convert(self, context: ConversionContext) -> None:
        context.abort_if_requested()
        renderer = structure_xml if self._mode == "structure" else spreadsheetml
        context.target_path.write_text(renderer(context.source_path), encoding="utf-8")
