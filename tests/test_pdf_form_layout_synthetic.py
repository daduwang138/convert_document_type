"""票据按坐标重建的离线回归：用合成 PDF，不依赖被忽略的真实样本。

真实样本测试见 test_pdf_form_layout.py；这里保证没有样本时也能守住
「表单识别 → 坐标重建 → DOCX 出表」这条主链路。
"""

from __future__ import annotations

from pathlib import Path

import pymupdf

from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.factory import build_converter_registry
from convert_tool.infrastructure.converters.pdf_form_layout import looks_like_form_document

_KEY = ConversionKey(FileFormat("pdf"), FileFormat("docx"))


def _synthetic_invoice(path: Path) -> None:
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    for x in (50, 550):
        page.draw_line((x, 80), (x, 700), color=(0.5, 0, 0), width=1)
    for y in (100, 200, 300, 700):
        page.draw_line((50, y), (550, y), color=(0.5, 0, 0), width=1)
    # 内建 CJK 字体，保证 get_text 能取到票据关键词。
    page.insert_text((100, 150), "增值税发票", fontsize=12, fontname="china-s")
    page.insert_text((100, 250), "项目名称", fontsize=10, fontname="china-s")
    document.save(str(path))
    document.close()


def test_synthetic_invoice_is_recognized_as_form(tmp_path):
    source = tmp_path / "synthetic.pdf"
    _synthetic_invoice(source)
    assert looks_like_form_document(source) is True


def test_synthetic_invoice_is_rebuilt_into_docx_table(tmp_path):
    from docx import Document

    source = tmp_path / "synthetic.pdf"
    target = tmp_path / "result.docx"
    _synthetic_invoice(source)

    build_converter_registry().resolve(_KEY).convert(ConversionContext(_KEY, source, target))

    document = Document(str(target))
    assert len(document.tables) == 1
    texts = [cell.text for row in document.tables[0].rows for cell in row.cells]
    assert any("增值税发票" in text for text in texts)
    assert any("项目名称" in text for text in texts)
