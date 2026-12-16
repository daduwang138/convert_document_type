from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import yaml

from convert_tool.domain.exceptions import ConversionError

from .contracts import ConversionContext
from .text import xml_compatible


def _load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, OSError) as error:
        raise ConversionError(f"JSON 解析失败: {error}") from error


def _load_yaml(path: Path) -> Any:
    try:
        documents = list(yaml.safe_load_all(path.read_text(encoding="utf-8-sig")))
    except (yaml.YAMLError, OSError, UnicodeError) as error:
        raise ConversionError(f"YAML 解析失败: {error}") from error
    documents = [item for item in documents if item is not None]
    if not documents:
        raise ConversionError("YAML 内容为空")
    return documents[0] if len(documents) == 1 else documents


def _rows_from_json(payload: Any) -> list[list[Any]]:
    """支持对象数组、二维数组、标量数组与键值对象四种常见形状。"""
    if isinstance(payload, list):
        if not payload:
            raise ConversionError("JSON 数据为空，无法生成表格")
        if all(isinstance(item, dict) for item in payload):
            headers: list[str] = []
            for item in payload:
                for key in item:
                    if key not in headers:
                        headers.append(str(key))
            rows: list[list[Any]] = [headers]
            for item in payload:
                rows.append([item.get(key, "") for key in headers])
            return rows
        if all(isinstance(item, (list, tuple)) for item in payload):
            return [list(item) for item in payload]
        return [[item] for item in payload]
    if isinstance(payload, dict):
        return [["key", "value"], *[[key, value] for key, value in payload.items()]]
    raise ConversionError("结构化数据顶层必须是数组或对象")


def _scalar(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def _write_rows_to_xlsx(rows: list[list[Any]], context: ConversionContext) -> None:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    for row in rows:
        context.abort_if_requested()
        sheet.append([xml_compatible(_scalar(value)) for value in row])
        for cell in sheet[sheet.max_row]:
            if cell.data_type == "f" and isinstance(cell.value, str):
                cell.data_type = "s"
    workbook.save(context.target_path)


class JsonToXlsxConverter:
    def convert(self, context: ConversionContext) -> None:
        rows = _rows_from_json(_load_json(context.source_path))
        _write_rows_to_xlsx(rows, context)


class JsonToCsvConverter:
    def convert(self, context: ConversionContext) -> None:
        rows = _rows_from_json(_load_json(context.source_path))
        delimiter = "\t" if context.key.target.value == "tsv" else ","
        with context.target_path.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.writer(stream, delimiter=delimiter)
            for row in rows:
                context.abort_if_requested()
                writer.writerow([_scalar(value) for value in row])


class CsvToJsonConverter:
    def convert(self, context: ConversionContext) -> None:
        delimiter = "\t" if context.key.source.value == "tsv" else ","
        with context.source_path.open("r", newline="", encoding="utf-8-sig") as stream:
            reader = csv.DictReader(stream, delimiter=delimiter)
            rows = []
            for row in reader:
                context.abort_if_requested()
                rows.append(row)
        if not rows:
            raise ConversionError("CSV/TSV 没有数据行（首行需为表头）")
        context.target_path.write_text(
            json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8"
        )


class JsonToYamlConverter:
    def convert(self, context: ConversionContext) -> None:
        payload = _load_json(context.source_path)
        text = yaml.safe_dump(
            payload,
            allow_unicode=True,
            sort_keys=False,
            default_flow_style=False,
        )
        context.target_path.write_text(text, encoding="utf-8")


class YamlToJsonConverter:
    def convert(self, context: ConversionContext) -> None:
        payload = _load_yaml(context.source_path)
        context.target_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )


class YamlToCsvConverter:
    def convert(self, context: ConversionContext) -> None:
        rows = _rows_from_json(_load_yaml(context.source_path))
        with context.target_path.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.writer(stream)
            for row in rows:
                context.abort_if_requested()
                writer.writerow([_scalar(value) for value in row])


class YamlToXlsxConverter:
    def convert(self, context: ConversionContext) -> None:
        rows = _rows_from_json(_load_yaml(context.source_path))
        _write_rows_to_xlsx(rows, context)
