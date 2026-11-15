from __future__ import annotations

import sys
from pathlib import Path

import pytest

from convert_tool.domain.value_objects import (
    ConversionKey,
    FileFormat,
    RegionKind,
)
from convert_tool.infrastructure.analysis.pdf_analysis import PyMuPdfDocumentAnalyzer
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.table import PdfToXlsxConverter

sys.path.insert(0, str(Path(__file__).parent / "fixtures"))
from eval_samples import EXPECTED_REGIONS, make_mixed_layout_pdf, make_table_pdf

MIN_CELL_RECALL = 0.8
MIN_REGION_RECALL = 0.8


def test_table_cell_recall_baseline(tmp_path):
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
    extracted = [
        ["" if cell.value is None else str(cell.value) for cell in row]
        for row in workbook.active.iter_rows()
    ]
    wanted = {value for row in expected for value in row}
    found = {value for row in extracted for value in row if value}
    recall = len(wanted & found) / len(wanted)
    print(f"EVAL table_cell_recall={recall:.3f} sheets={len(workbook.sheetnames)}")

    assert recall >= MIN_CELL_RECALL


def test_layout_region_recall_baseline(tmp_path):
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

    assert recall >= MIN_REGION_RECALL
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
