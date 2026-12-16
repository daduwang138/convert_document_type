"""通用 XML 输入转 JSON/YAML 的结构约定测试。"""

import json

import pytest
import yaml

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.data import (
    XmlToJsonConverter,
    XmlToYamlConverter,
)


def _key(target: str) -> ConversionKey:
    return ConversionKey(FileFormat("xml"), FileFormat(target))


def test_xml_to_json_groups_attributes_repeated_children_and_text(tmp_path) -> None:
    source = tmp_path / "library.xml"
    target = tmp_path / "library.json"
    source.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<library name="示例库">
  <book id="1"><title>Python</title><price>42</price></book>
  <book id="2"><title>XML</title><price>37</price></book>
</library>
""",
        encoding="utf-8",
    )

    XmlToJsonConverter().convert(ConversionContext(_key("json"), source, target))
    payload = json.loads(target.read_text(encoding="utf-8"))

    assert payload == {
        "library": {
            "@name": "示例库",
            "book": [
                {
                    "@id": "1",
                    "title": "Python",
                    "price": "42",
                },
                {
                    "@id": "2",
                    "title": "XML",
                    "price": "37",
                },
            ],
        }
    }


def test_xml_to_yaml_preserves_namespace_and_leaf_attributes(tmp_path) -> None:
    source = tmp_path / "ns.xml"
    target = tmp_path / "ns.yaml"
    source.write_text(
        '<root xmlns="https://example.com/schema"><item code="a">内容</item></root>',
        encoding="utf-8",
    )

    XmlToYamlConverter().convert(ConversionContext(_key("yaml"), source, target))
    payload = yaml.safe_load(target.read_text(encoding="utf-8"))

    root = payload["{https://example.com/schema}root"]
    assert root["{https://example.com/schema}item"] == {
        "@code": "a",
        "#text": "内容",
    }


def test_xml_doctype_is_rejected(tmp_path) -> None:
    source = tmp_path / "doctype.xml"
    target = tmp_path / "out.json"
    source.write_text(
        '<?xml version="1.0"?><!DOCTYPE root [<!ENTITY x "safe">]><root>&x;</root>',
        encoding="utf-8",
    )

    with pytest.raises(ConversionError, match="DTD"):
        XmlToJsonConverter().convert(ConversionContext(_key("json"), source, target))
