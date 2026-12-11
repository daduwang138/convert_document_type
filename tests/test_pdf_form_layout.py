"""票据按坐标重建（对齐 WPS / 数科 Suwell）的结构回归。

这里不比对像素，而是验证「结构正确」：一张细网格表、每行 gridSpan 之和等于
网格列数、竖排标签、边框颜色与文字坐标都来自 PDF 原件。
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path

import pytest

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
SAMPLE = Path("tests/测试文件/电子发票 (6).pdf")

pytestmark = pytest.mark.skipif(not SAMPLE.is_file(), reason="缺少电子发票样本")


def _convert(target: Path) -> Path:
    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.factory import build_converter_registry

    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    build_converter_registry().resolve(key).convert(ConversionContext(key, SAMPLE, target))
    return target


def _spans(row) -> list[int]:
    result = []
    for tc in row._tr.findall(f"{W}tc"):
        grid_span = tc.find(f"{W}tcPr/{W}gridSpan")
        result.append(int(grid_span.get(f"{W}val")) if grid_span is not None else 1)
    return result


def test_invoice_is_rebuilt_as_coordinate_table(tmp_path):
    """发票应重建为一张细网格表，而不是 pdf2docx 的 5 列退化表。"""
    from docx import Document

    document = Document(str(_convert(tmp_path / "invoice.docx")))
    assert len(document.tables) == 1
    table = document.tables[0]
    assert len(table.columns) >= 10, f"明细表列数不足：{len(table.columns)}"

    # Word 表格的硬约束：每行 gridSpan 之和必须等于网格列数。
    for index, row in enumerate(table.rows):
        assert sum(_spans(row)) == len(table.columns), f"第 {index} 行列宽不闭合"

    # 购买方信息是竖排单元格（PDF 里逐字纵向堆叠）。
    first = table.rows[0]._tr.findall(f"{W}tc")[0]
    direction = first.find(f"{W}tcPr/{W}textDirection")
    assert direction is not None and direction.get(f"{W}val") == "tbRlV"

    # 边框颜色与粗细取自 PDF 的深红框线。
    borders = first.find(f"{W}tcPr/{W}tcBorders")
    assert borders is not None
    assert {edge.get(f"{W}color") for edge in borders} == {"800000"}


def test_invoice_text_keeps_pdf_coordinates(tmp_path):
    """文字左边界应与 PDF 坐标一致（误差 1.5 磅内）。"""
    from docx import Document

    document = Document(str(_convert(tmp_path / "invoice.docx")))
    table = document.tables[0]
    table_indent = int(table._tbl.tblPr.find(f"{W}tblInd").get(f"{W}w"))
    cursor = 248 + table_indent  # 左页边距 12.4 磅 = 248 twip

    positions: dict[str, float] = {}
    for row in table.rows:
        cell_x = cursor
        for tc in row._tr.findall(f"{W}tc"):
            tc_width = int(tc.find(f"{W}tcPr/{W}tcW").get(f"{W}w"))
            for paragraph in tc.findall(f"{W}p"):
                text = "".join(node.text or "" for node in paragraph.iter(f"{W}t")).strip()
                indent = paragraph.find(f"{W}pPr/{W}ind")
                left = int(indent.get(f"{W}left")) if indent is not None else 0
                if text:
                    positions.setdefault(text, (cell_x + left) / 20)
            cell_x += tc_width

    assert abs(positions["项目名称"] - 45.4) < 1.5
    assert abs(positions["数 量"] - 263.7) < 1.5
    assert abs(positions["单 价"] - 334.6) < 1.5
    assert abs(positions["名称：南京中兴新软件有限责任公司"] - 32.7) < 1.5
    assert abs(positions["100.318584070796"] - 297.4) < 1.5


def test_invoice_text_is_complete(tmp_path):
    """坐标重建不得丢字（字符级召回 ≥ 0.99）。"""
    import pymupdf

    from tools.eval_conversion import char_recall

    target = _convert(tmp_path / "invoice.docx")
    document = pymupdf.open(str(SAMPLE))
    reference = "".join(page.get_text("text") for page in document)
    document.close()
    xml = zipfile.ZipFile(target).read("word/document.xml").decode("utf-8")
    produced = "\n".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", xml))
    assert char_recall(reference, produced) >= 0.99


def test_plain_text_pdf_is_not_treated_as_form(tmp_path):
    """普通文本 PDF 不能被误判成票据而走坐标重建。"""
    import pymupdf

    from convert_tool.infrastructure.converters.pdf_form_layout import (
        looks_like_form_document,
    )

    path = tmp_path / "plain.pdf"
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 72), "A plain report without any invoice keywords", fontsize=12)
    document.save(str(path))
    document.close()
    assert not looks_like_form_document(path)
