from __future__ import annotations

import pytest

from convert_tool.domain.value_objects import (
    ConversionKey,
    FileFormat,
    RegionKind,
)
from convert_tool.infrastructure.analysis.pdf_analysis import PyMuPdfDocumentAnalyzer
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.table import PdfToXlsxConverter

from tests.fixtures.eval_samples import (
    EXPECTED_REGIONS,
    make_borderless_table_pdf,
    make_cross_page_table_pdf,
    make_mixed_layout_pdf,
    make_table_pdf,
)

BASELINE_CELL_ACCURACY = 1.0
BASELINE_REGION_RECALL = 1.0
TOLERANCE = 0.05
MIN_PRECISION = 0.95
MAX_REGIONS = 20


def all_sheet_matrix(workbook) -> list[list[str]]:
    return [
        ["" if cell.value is None else str(cell.value) for cell in row]
        for sheet in workbook.worksheets
        for row in sheet.iter_rows()
    ]


def cell_accuracy(expected, extracted) -> float:
    total = sum(len(row) for row in expected)
    matches = 0
    for row_index, row in enumerate(expected):
        for column_index, value in enumerate(row):
            if (
                row_index < len(extracted)
                and column_index < len(extracted[row_index])
                and extracted[row_index][column_index] == value
            ):
                matches += 1
    return matches / total


def value_precision(expected, extracted) -> float:
    wanted = {value for row in expected for value in row}
    found = {value for row in extracted for value in row if value}
    return len(wanted & found) / len(found) if found else 0.0


def test_table_cells_match_expected_matrix(tmp_path):
    pytest.importorskip("openpyxl")
    from openpyxl import load_workbook

    source = tmp_path / "table.pdf"
    target = tmp_path / "table.xlsx"
    expected = make_table_pdf(source)
    PdfToXlsxConverter().convert(
        ConversionContext(
            key=ConversionKey(FileFormat("pdf"), FileFormat("xlsx")),
            source_path=source,
            target_path=target,
        )
    )

    workbook = load_workbook(target)
    extracted = all_sheet_matrix(workbook)
    accuracy = cell_accuracy(expected, extracted)
    precision = value_precision(expected, extracted)
    print(
        f"EVAL cell_accuracy={accuracy:.3f} precision={precision:.3f} "
        f"sheets={len(workbook.sheetnames)} rows={len(extracted)}"
    )

    assert len(workbook.sheetnames) == 1
    assert accuracy >= BASELINE_CELL_ACCURACY - TOLERANCE
    assert precision >= MIN_PRECISION
    assert len(extracted) == len(expected)


def _convert_table(source, target) -> None:
    PdfToXlsxConverter().convert(
        ConversionContext(
            key=ConversionKey(FileFormat("pdf"), FileFormat("xlsx")),
            source_path=source,
            target_path=target,
        )
    )


def test_cross_page_table_merge_baseline(tmp_path):
    pytest.importorskip("openpyxl")
    from openpyxl import load_workbook

    source = tmp_path / "cross.pdf"
    target = tmp_path / "cross.xlsx"
    expected = make_cross_page_table_pdf(source)
    _convert_table(source, target)

    workbook = load_workbook(target)
    extracted = all_sheet_matrix(workbook)
    accuracy = cell_accuracy(expected, extracted)
    print(
        f"EVAL cross_page_accuracy={accuracy:.3f} sheets={len(workbook.sheetnames)} "
        f"rows={len(extracted)}"
    )

    assert len(workbook.sheetnames) == 1
    assert accuracy >= BASELINE_CELL_ACCURACY - TOLERANCE
    assert value_precision(expected, extracted) >= MIN_PRECISION
    assert len(extracted) == len(expected)


def test_borderless_table_baseline(tmp_path):
    pytest.importorskip("openpyxl")
    from openpyxl import load_workbook

    source = tmp_path / "borderless.pdf"
    target = tmp_path / "borderless.xlsx"
    expected = make_borderless_table_pdf(source)
    _convert_table(source, target)

    extracted = all_sheet_matrix(load_workbook(target))
    accuracy = cell_accuracy(expected, extracted)
    print(f"EVAL borderless_accuracy={accuracy:.3f} rows={len(extracted)}")

    assert accuracy >= BASELINE_CELL_ACCURACY - TOLERANCE
    assert value_precision(expected, extracted) >= MIN_PRECISION
    assert len(extracted) == len(expected)


def test_layout_region_recall_and_precision_baseline(tmp_path):
    source = tmp_path / "mixed.pdf"
    expected = make_mixed_layout_pdf(source)
    analysis = PyMuPdfDocumentAnalyzer().analyze(source)

    counts = {region.kind.value for region in analysis.regions}
    recall = len(set(expected) & counts) / len(expected)
    distribution = {
        kind: sum(1 for region in analysis.regions if region.kind.value == kind)
        for kind in expected
    }
    print(f"EVAL region_recall={recall:.3f} distribution={distribution}")

    assert recall >= BASELINE_REGION_RECALL - TOLERANCE
    assert len(analysis.regions) <= MAX_REGIONS
    assert all(count <= 10 for count in distribution.values())
    assert analysis.page_count == 1


def test_image_region_is_detected_via_xref(tmp_path):
    source = tmp_path / "mixed.pdf"
    make_mixed_layout_pdf(source)
    analysis = PyMuPdfDocumentAnalyzer().analyze(source)

    images = [region for region in analysis.regions if region.kind is RegionKind.IMAGE]
    assert len(images) == 1
    assert any(block.kind == "image" for block in analysis.blocks)


def test_eval_samples_contract():
    assert len(EXPECTED_REGIONS) == 5
    assert "formula" in EXPECTED_REGIONS
    assert len(make_table_pdf.__doc__ or "") > 0
