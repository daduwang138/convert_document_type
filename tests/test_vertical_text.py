"""竖排中文补回 pass 的测试。"""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest
from docx import Document
from docx.oxml.ns import qn

from convert_tool.infrastructure.converters.fidelity.vertical_text import (
    restore_vertical_text,
)

HEADER = "组织考生入场"


def _vertical_pdf(path: Path, text: str, *, pages: int = 3) -> Path:
    """生成一页把 `text` 逐字竖着写的 PDF（dir=(0,1)，每字一行）。"""
    document = pymupdf.open()
    for _ in range(pages):
        page = document.new_page(width=595, height=842)
        page.insert_text(
            (60, 100), "监考员甲在考场门口逐一核对考生准考证。", fontname="china-s", fontsize=11
        )
        y = 300.0
        for char in text:
            page.insert_text((120, y), char, fontname="china-s", fontsize=11, rotate=90)
            y += 11.0
    document.save(str(path))
    document.close()
    return path


def _docx(path: Path, paragraphs: list[str]) -> Path:
    document = Document()
    for text in paragraphs:
        document.add_paragraph(text)
    document.save(str(path))
    return path


def test_vertical_text_is_restored_as_rotated_cell(tmp_path: Path) -> None:
    pdf = _vertical_pdf(tmp_path / "v.pdf", HEADER)
    target = _docx(tmp_path / "out.docx", ["监考员甲在考场门口逐一核对考生准考证。"])

    assert restore_vertical_text(target, pdf) == 1

    document = Document(str(target))
    tables = document.tables
    assert len(tables) == 1
    cell = tables[0].cell(0, 0)
    assert cell.text == HEADER
    properties = cell._tc.tcPr
    direction = properties.find(qn("w:textDirection"))
    assert direction is not None
    assert direction.get(qn("w:val")) == "tbRlV"


def test_present_vertical_text_is_not_duplicated(tmp_path: Path) -> None:
    pdf = _vertical_pdf(tmp_path / "v.pdf", HEADER)
    target = _docx(tmp_path / "out.docx", [f"监考员甲核对考生准考证。{HEADER}"])

    assert restore_vertical_text(target, pdf) == 0
    assert not Document(str(target)).tables


def test_short_column_is_ignored(tmp_path: Path) -> None:
    """少于 4 字的竖排块（单字标签、页码）不补。"""
    pdf = _vertical_pdf(tmp_path / "v.pdf", "入场")
    target = _docx(tmp_path / "out.docx", ["监考员甲核对考生准考证。"])

    assert restore_vertical_text(target, pdf) == 0


def test_empty_body_is_untouched(tmp_path: Path) -> None:
    """固定版式产物没有正文段落（文字都在文本框里），一律不动，避免重复写入。"""
    pdf = _vertical_pdf(tmp_path / "v.pdf", HEADER)
    target = tmp_path / "empty.docx"
    Document().save(str(target))

    assert restore_vertical_text(target, pdf) == 0


@pytest.mark.parametrize("text", ["检查条形码粘贴情况", "清点密封"])
def test_various_headers(tmp_path: Path, text: str) -> None:
    pdf = _vertical_pdf(tmp_path / "v.pdf", text)
    target = _docx(tmp_path / "out.docx", ["监考员甲在考场门口逐一核对考生准考证。"])

    assert restore_vertical_text(target, pdf) == 1
    assert Document(str(target)).tables[0].cell(0, 0).text == text
