from __future__ import annotations

import pytest

from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.table import (
    PdfToXlsxConverter,
    TableData,
    _contains,
    _mark_placeholder,
    _merge_cross_page_table_data,
)
from tests.fixtures.eval_samples import (
    make_nested_table_pdf,
    make_table_pdf,
)

PLACEHOLDER = "【内嵌表格，已在独立工作表还原】"


def test_contains_detects_strict_inclusion():
    outer = (0.0, 0.0, 100.0, 100.0)

    assert _contains(outer, (10.0, 10.0, 50.0, 50.0)) is True
    assert _contains(outer, (0.0, 0.0, 100.0, 100.0)) is True
    assert _contains(outer, (200.0, 200.0, 300.0, 300.0)) is False


def test_mark_placeholder_replaces_flattened_nested_text():
    parent = TableData(values=[["a", "b"], ["c", "n1 n2\nn3 n4"]])
    nested = TableData(values=[["n1", "n2"], ["n3", "n4"]])

    updated = _mark_placeholder(parent, nested)

    assert updated.values[0] == ["a", "b"]
    assert updated.values[1] == ["c", PLACEHOLDER]
    assert parent.values[1][1] == "n1 n2\nn3 n4"


def test_cross_page_merge_preserves_nested_flag():
    first = TableData(
        values=[["H"], ["a"]], merges=(), nested=True
    )
    second = TableData(values=[["H"], ["b"]], nested=True)

    (merged,) = _merge_cross_page_table_data([(0, first), (1, second)])

    assert merged.nested is True
    assert merged.values == [["H"], ["a"], ["b"]]


def test_nested_pdf_writes_separate_structured_sheets(tmp_path):
    pytest.importorskip("openpyxl")
    from openpyxl import load_workbook

    source = tmp_path / "nested.pdf"
    target = tmp_path / "nested.xlsx"
    expected = make_nested_table_pdf(source)
    PdfToXlsxConverter().convert(
        ConversionContext(
            key=ConversionKey(FileFormat("pdf"), FileFormat("xlsx")),
            source_path=source,
            target_path=target,
        )
    )

    workbook = load_workbook(target)
    assert len(workbook.sheetnames) == 2
    assert sum("内嵌" in name for name in workbook.sheetnames) == 1

    matrices = {
        name: [
            ["" if cell.value is None else str(cell.value) for cell in row]
            for row in workbook[name].iter_rows()
        ]
        for name in workbook.sheetnames
    }
    assert expected["outer"] in matrices.values()
    assert expected["nested"] in matrices.values()


def test_plain_table_is_not_marked_as_nested(tmp_path):
    pytest.importorskip("openpyxl")
    from openpyxl import load_workbook

    source = tmp_path / "plain.pdf"
    target = tmp_path / "plain.xlsx"
    make_table_pdf(source)
    PdfToXlsxConverter().convert(
        ConversionContext(
            key=ConversionKey(FileFormat("pdf"), FileFormat("xlsx")),
            source_path=source,
            target_path=target,
        )
    )

    workbook = load_workbook(target)
    assert workbook.sheetnames == ["表1"]
    assert "内嵌" not in workbook.active.title
