"""扫描件 PDF → Excel：无文本层页要走 OCR 表格重建，而不是直接报错。"""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from convert_tool.domain.value_objects import ConversionKey, FileFormat, OcrLine
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.pdf import _pymupdf
from convert_tool.infrastructure.converters.table import PdfToXlsxConverter

_SOURCE_W, _SOURCE_H = 1200, 700
_XS = [40, 300, 560, 820, 1160]
_YS = [40, 180, 320, 460, 660]
_VALUES = [
    ["项目", "一班", "二班", "合计"],
    ["及格", "0", "5", "20"],
    ["优秀", "11", "1", "2.7%"],
    ["备注", "A", "B", "C"],
]


def _make_image_only_table_pdf(path: Path) -> None:
    """画一张带框线的表，再整张作为位图嵌入 PDF（无文本层，模拟扫描件）。"""
    image = Image.new("RGB", (_SOURCE_W, _SOURCE_H), "white")
    drawer = ImageDraw.Draw(image)
    for x in _XS:
        drawer.line((x, _YS[0], x, _YS[-1]), fill=(90, 90, 90), width=2)
    for y in _YS:
        drawer.line((_XS[0], y, _XS[-1], y), fill=(90, 90, 90), width=2)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    document = _pymupdf().open()
    page = document.new_page(width=841.89, height=595.28)
    page.insert_image(page.rect, stream=buffer.getvalue())
    document.save(path)
    document.close()


class _StubBoxOcr:
    """不依赖真实 OCR 模型：按渲染图比例返回已知单元格的文本框。"""

    def __init__(self) -> None:
        self.calls = 0

    def recognize_image_boxes(self, image_bytes: bytes):
        self.calls += 1
        with Image.open(io.BytesIO(image_bytes)) as image:
            width, height = image.size
        boxes: list[OcrLine] = []
        for row, values in enumerate(_VALUES):
            for column, value in enumerate(values):
                left = _XS[column] / _SOURCE_W * width
                right = _XS[column + 1] / _SOURCE_W * width
                top = _YS[row] / _SOURCE_H * height
                bottom = _YS[row + 1] / _SOURCE_H * height
                center_x = (left + right) / 2
                center_y = (top + bottom) / 2
                boxes.append(
                    OcrLine(
                        text=value,
                        bbox=(
                            center_x - (right - left) * 0.2,
                            center_y - (bottom - top) * 0.2,
                            center_x + (right - left) * 0.2,
                            center_y + (bottom - top) * 0.2,
                        ),
                    )
                )
        return tuple(boxes)


def test_scanned_pdf_to_xlsx_rebuilds_table_with_ocr(tmp_path):
    pytest.importorskip("openpyxl")
    from openpyxl import load_workbook

    source = tmp_path / "scanned_table.pdf"
    target = tmp_path / "scanned_table.xlsx"
    _make_image_only_table_pdf(source)
    engine = _StubBoxOcr()
    PdfToXlsxConverter(engine).convert(
        ConversionContext(
            key=ConversionKey(FileFormat("pdf"), FileFormat("xlsx")),
            source_path=source,
            target_path=target,
        )
    )

    assert engine.calls >= 1
    workbook = load_workbook(target)
    assert workbook.sheetnames == ["表1"]
    sheet = workbook["表1"]
    rows = [[sheet.cell(row, column).value or "" for column in range(1, 5)] for row in range(1, 5)]
    assert rows == _VALUES
