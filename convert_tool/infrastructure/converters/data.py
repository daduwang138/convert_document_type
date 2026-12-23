from __future__ import annotations

import codecs
import csv
import json
import re
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import yaml

from convert_tool.domain.exceptions import ConversionError
from convert_tool.infrastructure.csv_safety import structured_csv_cell

from .contracts import ConversionContext
from .text import xml_compatible


def _load_json(path: Path) -> Any:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as error:
        raise ConversionError("JSON 文件不是有效的 UTF-8 编码，请转换为 UTF-8 后重试") from error
    except OSError as error:
        raise ConversionError(f"JSON 解析失败: {error}") from error
    try:
        return json.loads(text)
    except json.JSONDecodeError as error:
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


def _xml_element_to_data(element: ET.Element) -> str | dict[str, Any]:
    """把数据型 XML 元素转成 JSON/YAML 友好的字典。

    属性使用 ``@name``，文本使用 ``#text``；同名子元素聚合为数组。XML 命名空间按
    ElementTree 的 ``{uri}local`` 原样保留，避免静默丢命名空间。混合内容的文本顺序
    不是本转换器目标，尾部文本不参与数据树。
    """
    attributes = {f"@{key}": value for key, value in element.attrib.items()}
    children = list(element)
    text = (element.text or "").strip()
    node: dict[str, Any] = dict(attributes)

    if not children:
        if not attributes:
            return text
        if text:
            node["#text"] = text
        return node

    if text:
        node["#text"] = text
    for child in children:
        value = _xml_element_to_data(child)
        tag = child.tag
        if tag in node:
            existing = node[tag]
            if isinstance(existing, list):
                existing.append(value)
            else:
                node[tag] = [existing, value]
        else:
            node[tag] = value
    return node


def _decode_xml_bytes(raw: bytes) -> str:
    """按 BOM / XML 声明的编码解码；Expat 本身不支持 GBK 等多字节编码。"""
    if raw.startswith(codecs.BOM_UTF8):
        return raw.decode("utf-8-sig")
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return raw.decode("utf-16")
    if raw.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        return raw.decode("utf-32")
    match = re.match(
        rb"\s*<\?xml[^>]*?encoding\s*=\s*['\"]([A-Za-z0-9._-]+)['\"]",
        raw[:256],
        flags=re.IGNORECASE,
    )
    encoding = match.group(1).decode("ascii") if match else "utf-8"
    if encoding.lower().replace("_", "-") == "utf-8":
        return raw.decode("utf-8-sig")
    return raw.decode(encoding)


def _load_xml(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise ConversionError(f"XML 读取失败: {error}") from error
    try:
        content = _decode_xml_bytes(raw)
    except LookupError as error:
        raise ConversionError(f"XML 解析失败: 不支持的字符编码 {error}") from error
    except UnicodeError as error:
        raise ConversionError(
            f"XML 解析失败: 编码与文件内容不匹配，请转换为 UTF-8 或修正声明（{error}）"
        ) from error

    # 标准库 ElementTree 不解析外部实体，但内部 DTD 实体仍可能造成展开放大；
    # 通用数据转换不需要 DTD，直接拒绝并给出明确错误。
    if re.search(r"<!DOCTYPE\b", content, flags=re.IGNORECASE):
        raise ConversionError("暂不支持含 DTD 声明的 XML，请移除 DTD 后重试")

    try:
        root = ET.fromstring(content)
    except ET.ParseError as error:
        raise ConversionError(f"XML 解析失败: {error}") from error
    return {root.tag: _xml_element_to_data(root)}


def _rows_from_json(payload: Any) -> list[list[Any]]:
    """支持对象数组、二维数组、标量数组与键值对象四种常见形状。"""
    if isinstance(payload, list):
        if not payload:
            raise ConversionError("JSON 数据为空，无法生成表格")
        if all(isinstance(item, dict) for item in payload):
            keys: list[Any] = []
            headers: list[str] = []
            for item in payload:
                for key in item:
                    if key not in keys:
                        keys.append(key)
                        headers.append(str(key))
            rows: list[list[Any]] = [headers]
            for item in payload:
                rows.append([item.get(key, "") for key in keys])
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


def append_xlsx_row(sheet, row: Sequence[object]) -> None:
    """写入一行并中和公式：CSV/JSON/YAML 数据不得被 Excel 当公式执行。"""
    sheet.append([xml_compatible(_scalar(value)) for value in row])
    for cell in sheet[sheet.max_row]:
        if cell.data_type == "f" and isinstance(cell.value, str):
            cell.data_type = "s"


def _write_rows_to_xlsx(rows: list[list[Any]], context: ConversionContext) -> None:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    for row in rows:
        context.abort_if_requested()
        append_xlsx_row(sheet, row)
    workbook.save(context.target_path)


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _write_yaml(path: Path, payload: Any) -> None:
    path.write_text(
        yaml.safe_dump(
            payload,
            allow_unicode=True,
            sort_keys=False,
            default_flow_style=False,
        ),
        encoding="utf-8",
    )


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
                writer.writerow([structured_csv_cell(value) for value in row])


class CsvToJsonConverter:
    def convert(self, context: ConversionContext) -> None:
        delimiter = "\t" if context.key.source.value == "tsv" else ","
        rows: list[dict[Any, Any]] = []
        try:
            with context.source_path.open("r", newline="", encoding="utf-8-sig") as stream:
                reader = csv.DictReader(stream, delimiter=delimiter)
                fieldnames = reader.fieldnames
                if fieldnames is not None:
                    seen: set[str] = set()
                    duplicates: list[str] = []
                    for name in fieldnames:
                        if name in seen:
                            duplicates.append(name)
                        seen.add(name)
                    if duplicates:
                        labels = "、".join(name or "(空列名)" for name in duplicates)
                        raise ConversionError(f"CSV/TSV 表头存在重复列名：{labels}")
                    for row in reader:
                        context.abort_if_requested()
                        if None in row:
                            raise ConversionError(
                                f"CSV/TSV 第 {reader.line_num} 行列数多于表头（{len(fieldnames)} 列）"
                            )
                        rows.append(row)
        except ConversionError:
            raise
        except UnicodeDecodeError as error:
            raise ConversionError(
                "CSV/TSV 文件不是有效的 UTF-8 编码，请转换为 UTF-8 后重试"
            ) from error
        except (csv.Error, OSError) as error:
            raise ConversionError(f"CSV/TSV 解析失败: {error}") from error
        if not rows:
            raise ConversionError("CSV/TSV 没有数据行（首行需为表头）")
        context.target_path.write_text(
            json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8"
        )


class JsonToYamlConverter:
    def convert(self, context: ConversionContext) -> None:
        _write_yaml(context.target_path, _load_json(context.source_path))


class YamlToJsonConverter:
    def convert(self, context: ConversionContext) -> None:
        _write_json(context.target_path, _load_yaml(context.source_path))


class YamlToCsvConverter:
    def convert(self, context: ConversionContext) -> None:
        rows = _rows_from_json(_load_yaml(context.source_path))
        with context.target_path.open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.writer(stream)
            for row in rows:
                context.abort_if_requested()
                writer.writerow([structured_csv_cell(value) for value in row])


class YamlToXlsxConverter:
    def convert(self, context: ConversionContext) -> None:
        rows = _rows_from_json(_load_yaml(context.source_path))
        _write_rows_to_xlsx(rows, context)


class XmlToJsonConverter:
    def convert(self, context: ConversionContext) -> None:
        _write_json(context.target_path, _load_xml(context.source_path))


class XmlToYamlConverter:
    def convert(self, context: ConversionContext) -> None:
        _write_yaml(context.target_path, _load_xml(context.source_path))
