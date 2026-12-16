"""YAML 与 JSON/表格结构化数据转换测试。"""

import json

import pytest
import yaml
from openpyxl import load_workbook

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.data import (
    JsonToYamlConverter,
    YamlToCsvConverter,
    YamlToJsonConverter,
    YamlToXlsxConverter,
)
from convert_tool.infrastructure.validation import MagicNumberValidator


def _key(source: str, target: str) -> ConversionKey:
    return ConversionKey(FileFormat(source), FileFormat(target))


def test_yml_alias_and_plain_text_validation(tmp_path) -> None:
    assert FileFormat.from_filename("config.yml").value == "yaml"
    path = tmp_path / "config.yaml"
    path.write_text("name: 测试\n", encoding="utf-8")
    with path.open("rb") as stream:
        MagicNumberValidator().validate(path.name, stream)


def test_json_yaml_round_trip_preserves_chinese_and_order(tmp_path) -> None:
    json_path = tmp_path / "data.json"
    yaml_path = tmp_path / "data.yaml"
    back_json = tmp_path / "back.json"
    payload = {"名称": "张三", "scores": [90, 88], "active": True}
    json_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    JsonToYamlConverter().convert(ConversionContext(_key("json", "yaml"), json_path, yaml_path))
    text = yaml_path.read_text(encoding="utf-8")
    assert "名称: 张三" in text
    assert list(yaml.safe_load(text).keys()) == ["名称", "scores", "active"]

    YamlToJsonConverter().convert(ConversionContext(_key("yaml", "json"), yaml_path, back_json))
    assert json.loads(back_json.read_text(encoding="utf-8")) == payload


def test_yaml_object_array_to_csv_and_xlsx(tmp_path) -> None:
    yaml_path = tmp_path / "people.yaml"
    csv_path = tmp_path / "people.csv"
    xlsx_path = tmp_path / "people.xlsx"
    yaml_path.write_text(
        "- name: 张三\n  age: 42\n- name: 李四\n  age: 37\n",
        encoding="utf-8",
    )

    YamlToCsvConverter().convert(ConversionContext(_key("yaml", "csv"), yaml_path, csv_path))
    assert csv_path.read_text(encoding="utf-8-sig").splitlines() == [
        "name,age",
        "张三,42",
        "李四,37",
    ]

    YamlToXlsxConverter().convert(ConversionContext(_key("yaml", "xlsx"), yaml_path, xlsx_path))
    workbook = load_workbook(xlsx_path)
    assert list(workbook.active.iter_rows(values_only=True)) == [
        ("name", "age"),
        ("张三", "42"),
        ("李四", "37"),
    ]


def test_yaml_rejects_python_object_tags(tmp_path) -> None:
    yaml_path = tmp_path / "unsafe.yaml"
    json_path = tmp_path / "unsafe.json"
    yaml_path.write_text(
        "value: !!python/object/apply:os.system ['echo no']\n",
        encoding="utf-8",
    )

    with pytest.raises(ConversionError, match="YAML"):
        YamlToJsonConverter().convert(ConversionContext(_key("yaml", "json"), yaml_path, json_path))
