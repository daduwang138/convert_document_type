from __future__ import annotations

import csv
import json

import pytest

from convert_tool.domain.exceptions import ConversionError, TaskCancelledError
from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.data import (
    CsvToJsonConverter,
    JsonToCsvConverter,
    JsonToXlsxConverter,
    JsonToYamlConverter,
    XmlToJsonConverter,
    YamlToCsvConverter,
)
from convert_tool.infrastructure.converters.factory import build_converter_registry
from convert_tool.infrastructure.converters.markup import (
    HtmlToTextConverter,
    MarkdownToHtmlConverter,
    MarkdownToTextConverter,
    html_to_text,
    markdown_to_html,
)
from convert_tool.infrastructure.converters.spreadsheet import (
    CsvToXlsxConverter,
    SpreadsheetToCsvConverter,
    SpreadsheetToJsonConverter,
)

NEW_KEYS = (
    ("json", "xlsx"),
    ("json", "csv"),
    ("csv", "json"),
    ("md", "html"),
    ("md", "txt"),
    ("html", "txt"),
)


def context(tmp_path, source: str, target: str, should_abort=None):
    return ConversionContext(
        key=ConversionKey(FileFormat(source), FileFormat(target)),
        source_path=tmp_path / f"input.{source}",
        target_path=tmp_path / f"output.{target}",
        should_abort=should_abort,
    )


def test_registry_exposes_p4_capabilities():
    registry = build_converter_registry()
    keys = {(str(item.key.source), str(item.key.target)) for item in registry.capabilities()}

    assert set(NEW_KEYS) <= keys
    assert all(
        item.available
        for item in registry.capabilities()
        if (str(item.key.source), str(item.key.target)) in NEW_KEYS
    )


def test_json_object_array_to_xlsx(tmp_path):
    ctx = context(tmp_path, "json", "xlsx")
    ctx.source_path.write_text(
        json.dumps(
            [
                {"name": "Alice", "score": 90},
                {"name": "Bob", "extra": 1},
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    JsonToXlsxConverter().convert(ctx)

    from openpyxl import load_workbook

    rows = [
        [cell.value for cell in row] for row in load_workbook(ctx.target_path).active.iter_rows()
    ]
    assert rows[0] == ["name", "score", "extra"]
    assert rows[1] == ["Alice", "90", None]
    assert rows[2] == ["Bob", None, "1"]


def test_json_dict_to_csv(tmp_path):
    ctx = context(tmp_path, "json", "csv")
    ctx.source_path.write_text('{"a": 1, "b": [2, 3]}', encoding="utf-8")

    JsonToCsvConverter().convert(ctx)

    rows = list(csv.reader(ctx.target_path.open(encoding="utf-8-sig")))
    assert rows == [["key", "value"], ["a", "1"], ["b", "[2, 3]"]]


def test_csv_to_json_uses_header(tmp_path):
    ctx = context(tmp_path, "csv", "json")
    ctx.source_path.write_text("name,score\nAlice,90\nBob,80\n", encoding="utf-8")

    CsvToJsonConverter().convert(ctx)

    assert json.loads(ctx.target_path.read_text(encoding="utf-8")) == [
        {"name": "Alice", "score": "90"},
        {"name": "Bob", "score": "80"},
    ]


def test_invalid_json_shapes_are_rejected(tmp_path):
    for payload, converter, target in (
        ("42", JsonToCsvConverter(), "csv"),
        ("[]", JsonToCsvConverter(), "csv"),
    ):
        ctx = context(tmp_path, "json", target)
        ctx.source_path.write_text(payload, encoding="utf-8")
        with pytest.raises(ConversionError):
            converter.convert(ctx)

    ctx = context(tmp_path, "csv", "json")
    ctx.source_path.write_text("name\n", encoding="utf-8")
    with pytest.raises(ConversionError, match="没有数据行"):
        CsvToJsonConverter().convert(ctx)


def test_formula_like_json_values_stay_text(tmp_path):
    ctx = context(tmp_path, "json", "xlsx")
    ctx.source_path.write_text('[{"formula": "=SUM(1+1)", "name": "+cmd"}]', encoding="utf-8")

    JsonToXlsxConverter().convert(ctx)

    from openpyxl import load_workbook

    sheet = load_workbook(ctx.target_path).active
    assert sheet.cell(row=2, column=1).data_type == "s"
    assert sheet.cell(row=2, column=2).data_type == "s"


def test_markdown_to_html_renders_common_blocks():
    html = markdown_to_html(
        "# Title\n\n- first\n- second\n\n1. one\n\n**bold** and `code`\n"
        "and [link](https://example.com)\n\n```py\nprint(1)\n```\n\n---\n"
    )

    compact = html.replace("\n", "")
    assert "<h1>Title</h1>" in compact
    assert "<ul><li>first</li>" in compact
    assert "<ol><li>one</li>" in compact
    assert "<strong>bold</strong>" in html
    assert "<code>code</code>" in html
    assert '<a href="https://example.com">link</a>' in html
    assert '<pre><code class="language-py">print(1)</code></pre>' in html
    assert "<hr>" in html


def test_html_to_text_strips_markup_and_scripts():
    text = html_to_text(
        "<html><body><h1>Heading</h1><p>Hello <b>world</b></p>"
        "<script>alert(1)</script><style>p{}</style></body></html>"
    )

    assert "Heading" in text
    assert "Hello world" in text
    assert "alert" not in text
    assert "p{}" not in text


def test_markdown_and_html_converters_write_files(tmp_path):
    md = context(tmp_path, "md", "html")
    md.source_path.write_text("# Doc\n\nText\n", encoding="utf-8")
    MarkdownToHtmlConverter().convert(md)
    assert "<h1>Doc</h1>" in md.target_path.read_text(encoding="utf-8")

    html = context(tmp_path, "html", "txt")
    html.source_path.write_text(md.target_path.read_text(encoding="utf-8"), encoding="utf-8")
    HtmlToTextConverter().convert(html)
    assert "Doc" in html.target_path.read_text(encoding="utf-8")

    text = context(tmp_path, "md", "txt")
    text.source_path.write_text("# Doc\n\nText\n", encoding="utf-8")
    MarkdownToTextConverter().convert(text)
    assert text.target_path.read_text(encoding="utf-8").splitlines() == ["Doc", "Text"]


def test_p4_converters_honour_cancellation(tmp_path):
    ctx = context(tmp_path, "json", "csv", should_abort=lambda: True)
    ctx.source_path.write_text('{"a": 1}', encoding="utf-8")

    with pytest.raises(TaskCancelledError):
        JsonToCsvConverter().convert(ctx)


@pytest.mark.parametrize(
    ("source_format", "target_format", "payload", "converter"),
    [
        ("json", "yaml", b'{"a": "\xff"}', JsonToYamlConverter),
        ("csv", "json", b"a,b\n\xff\xfe,2\n", CsvToJsonConverter),
        ("csv", "xlsx", b"a,b\n\xff\xfe,2\n", CsvToXlsxConverter),
        (
            "xml",
            "json",
            b'<?xml version="1.0" encoding="utf-8"?><root>\xff</root>',
            XmlToJsonConverter,
        ),
    ],
)
def test_non_utf8_structured_inputs_raise_conversion_error(
    tmp_path, source_format, target_format, payload, converter
):
    ctx = context(tmp_path, source_format, target_format)
    ctx.source_path.write_bytes(payload)

    with pytest.raises(ConversionError, match="UTF-8"):
        converter().convert(ctx)


def test_csv_duplicate_headers_are_rejected_instead_of_losing_columns(tmp_path):
    ctx = context(tmp_path, "csv", "json")
    ctx.source_path.write_text("a,a\n1,2\n3,4\n", encoding="utf-8")

    with pytest.raises(ConversionError, match="重复列名"):
        CsvToJsonConverter().convert(ctx)


def test_csv_extra_columns_are_rejected_instead_of_json_null_key(tmp_path):
    ctx = context(tmp_path, "csv", "json")
    ctx.source_path.write_text("a,b\n1,2,3\n", encoding="utf-8")

    with pytest.raises(ConversionError, match="多于表头"):
        CsvToJsonConverter().convert(ctx)


def test_xml_honours_declared_non_utf8_encoding(tmp_path):
    ctx = context(tmp_path, "xml", "json")
    ctx.source_path.write_bytes(
        '<?xml version="1.0" encoding="gbk"?><root><name>中文</name></root>'.encode("gbk")
    )

    XmlToJsonConverter().convert(ctx)

    assert json.loads(ctx.target_path.read_text(encoding="utf-8")) == {"root": {"name": "中文"}}


def test_yaml_non_string_keys_keep_values_in_csv(tmp_path):
    ctx = context(tmp_path, "yaml", "csv")
    ctx.source_path.write_text("- 1: a\n- 2: b\n", encoding="utf-8")

    YamlToCsvConverter().convert(ctx)

    rows = list(csv.reader(ctx.target_path.open(encoding="utf-8-sig")))
    assert rows == [["1", "2"], ["a", ""], ["", "b"]]


def test_xlsx_formula_without_cached_value_falls_back_to_formula_text(tmp_path):
    from openpyxl import Workbook

    source = tmp_path / "formula.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["a", "b", "sum"])
    sheet.append([2, 3, "=A2+B2"])
    workbook.save(source)

    csv_target = tmp_path / "formula.csv"
    csv_ctx = ConversionContext(
        ConversionKey(FileFormat("xlsx"), FileFormat("csv")), source, csv_target
    )
    SpreadsheetToCsvConverter().convert(csv_ctx)
    rows = list(csv.reader(csv_target.open(encoding="utf-8-sig")))
    assert rows == [["a", "b", "sum"], ["2", "3", "'=A2+B2"]]

    json_target = tmp_path / "formula.json"
    json_ctx = ConversionContext(
        ConversionKey(FileFormat("xlsx"), FileFormat("json")), source, json_target
    )
    SpreadsheetToJsonConverter().convert(json_ctx)
    payload = json.loads(json_target.read_text(encoding="utf-8"))
    assert payload == [["a", "b", "sum"], [2, 3, "=A2+B2"]]
