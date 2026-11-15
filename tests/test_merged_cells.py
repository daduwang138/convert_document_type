from __future__ import annotations

import pytest

from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.table import (
    TableData,
    PdfToXlsxConverter,
    _extract_table,
    _merge_cross_page_table_data,
)
from tests.fixtures.eval_samples import make_merged_cell_table_pdf


class FakeTable:
    def __init__(self, raw) -> None:
        self._raw = raw

    def extract(self):
        return self._raw


def test_extract_table_detects_horizontal_merge():
    data = _extract_table(
        FakeTable([["Merged", None, "C"], ["a", "b", "c"]])
    )

    assert data is not None
    assert data.merges == ((0, 0, 0, 1),)
    assert data.values[0] == ["Merged", "", "C"]


def test_extract_table_detects_vertical_merge():
    data = _extract_table(FakeTable([["H", "B"], [None, "x"]]))

    assert data is not None
    assert data.merges == ((0, 0, 1, 0),)


def test_extract_table_drops_empty_rows_and_keeps_no_merges():
    data = _extract_table(FakeTable([["a", "b"], ["", ""], ["c", "d"]]))

    assert data is not None
    assert data.values == [["a", "b"], ["c", "d"]]
    assert data.merges == ()


def test_cross_page_merge_offsets_merge_ranges():
    first = TableData(values=[["H", "Q"], ["a", "1"]], merges=((0, 0, 0, 0),))
    second = TableData(
        values=[["H", "Q"], ["b", "2"], ["c", "3"]],
        merges=((0, 0, 0, 0), (1, 0, 1, 1)),
    )

    merged = _merge_cross_page_table_data([(0, first), (1, second)])

    assert len(merged) == 1
    assert merged[0].values == [["H", "Q"], ["a", "1"], ["b", "2"], ["c", "3"]]
    assert (0, 0, 0, 0) in merged[0].merges
    assert (2, 0, 2, 1) in merged[0].merges
    assert sum(1 for item in merged[0].merges if item[0] == 0) == 1


def test_merged_cell_pdf_writes_excel_merge(tmp_path):
    pytest.importorskip("openpyxl")
    from openpyxl import load_workbook

    source = tmp_path / "merged.pdf"
    target = tmp_path / "merged.xlsx"
    expected = make_merged_cell_table_pdf(source)
    PdfToXlsxConverter().convert(
        ConversionContext(
            key=ConversionKey(FileFormat("pdf"), FileFormat("xlsx")),
            source_path=source,
            target_path=target,
        )
    )

    workbook = load_workbook(target)
    sheet = workbook.active
    ranges = {str(item) for item in sheet.merged_cells.ranges}
    assert "A1:B1" in ranges
    assert sheet["A1"].value == "Merged"
    assert sheet["B1"].value is None
    matrix = [
        ["" if cell.value is None else str(cell.value) for cell in row]
        for row in sheet.iter_rows()
    ]
    assert matrix == expected
