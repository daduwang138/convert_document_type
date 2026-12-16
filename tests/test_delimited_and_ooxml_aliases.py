"""TSV 分隔文本与 OOXML 宏/放映格式别名测试。"""

import json

from openpyxl import Workbook, load_workbook

from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.data import CsvToJsonConverter, JsonToCsvConverter
from convert_tool.infrastructure.converters.spreadsheet import (
    CsvToXlsxConverter,
    SpreadsheetToCsvConverter,
)


def _key(source: str, target: str) -> ConversionKey:
    return ConversionKey(FileFormat(source), FileFormat(target))


def test_tsv_to_xlsx_uses_tab_delimiter(tmp_path) -> None:
    source = tmp_path / "data.tsv"
    target = tmp_path / "data.xlsx"
    source.write_text("name\tvalue\n张三\t42\n", encoding="utf-8")

    CsvToXlsxConverter().convert(ConversionContext(_key("tsv", "xlsx"), source, target))

    workbook = load_workbook(target)
    rows = list(workbook.active.iter_rows(values_only=True))
    assert rows == [("name", "value"), ("张三", "42")]


def test_xlsx_to_tsv_uses_tab_delimiter(tmp_path) -> None:
    xlsx = tmp_path / "data.xlsx"
    tsv = tmp_path / "data.tsv"
    workbook = Workbook()
    workbook.active.append(["name", "value"])
    workbook.active.append(["张三", "42"])
    workbook.save(xlsx)

    SpreadsheetToCsvConverter().convert(ConversionContext(_key("xlsx", "tsv"), xlsx, tsv))

    text = tsv.read_text(encoding="utf-8-sig")
    assert "name\tvalue" in text
    assert "张三\t42" in text
    assert "," not in text.splitlines()[0]


def test_tsv_json_round_trip(tmp_path) -> None:
    tsv = tmp_path / "data.tsv"
    json_path = tmp_path / "data.json"
    back_tsv = tmp_path / "back.tsv"
    tsv.write_text("a\tb\n1\t2\n", encoding="utf-8")

    CsvToJsonConverter().convert(ConversionContext(_key("tsv", "json"), tsv, json_path))
    assert json.loads(json_path.read_text(encoding="utf-8")) == [{"a": "1", "b": "2"}]

    JsonToCsvConverter().convert(ConversionContext(_key("json", "tsv"), json_path, back_tsv))
    assert back_tsv.read_text(encoding="utf-8-sig").splitlines() == ["a\tb", "1\t2"]


def test_ooxml_macro_and_slideshow_extensions_alias_to_engines() -> None:
    assert FileFormat.from_filename("report.docm").value == "docx"
    assert FileFormat.from_filename("book.xlsm").value == "xlsx"
    assert FileFormat.from_filename("slides.pptm").value == "pptx"
    assert FileFormat.from_filename("show.ppsx").value == "pptx"
