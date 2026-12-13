"""pdf2docx 单页解析失败时不许丢页：逐页修复 + 固定版式兜底。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _make_pdf(path: Path, pages: int = 3) -> None:
    pymupdf = pytest.importorskip("pymupdf")
    document = pymupdf.open()
    for index in range(pages):
        page = document.new_page(width=400, height=500)
        page.insert_text((40, 80), f"Page {index + 1} heading", fontsize=16)
        page.insert_text((40, 120), f"Body text of page {index + 1}", fontsize=11)
    document.save(str(path))
    document.close()


def _texts(path: Path) -> str:
    """收集文档正文里所有 `w:t`：逐页回退会写进浮动文本框，普通段落拿不到文字。"""
    from docx import Document
    from docx.oxml.ns import qn

    document = Document(str(path))
    return "\n".join(node.text or "" for node in document.element.body.iter(qn("w:t")))


def test_page_by_page_repairs_broken_page(tmp_path, monkeypatch):
    from convert_tool.infrastructure.converters import pdf as pdf_module

    source = tmp_path / "three.pdf"
    _make_pdf(source, pages=3)
    target = tmp_path / "out.docx"

    original = pdf_module._convert_range
    calls = {"count": 0}

    def flaky(pdf_path, target_docx, multi_column, *, raw_exceptions=True):
        calls["count"] += 1
        if calls["count"] == 2:  # 第 2 页故意失败，模拟 pdf2docx 的 list index out of range
            raise RuntimeError("list index out of range")
        return original(pdf_path, target_docx, multi_column, raw_exceptions=raw_exceptions)

    monkeypatch.setattr(pdf_module, "_convert_range", flaky)
    pdf_module._convert_page_by_page(source, target, multi_column=False)

    text = _texts(target)
    for page_no in (1, 2, 3):
        assert f"Page {page_no} heading" in text, f"第 {page_no} 页内容丢失"


def test_convert_slice_falls_back_when_range_chunk_fails(tmp_path, monkeypatch):
    from convert_tool.infrastructure.converters import pdf as pdf_module

    source = tmp_path / "two.pdf"
    _make_pdf(source, pages=2)
    target = tmp_path / "slice.docx"

    def always_broken(pdf_path, target_docx, multi_column, *, raw_exceptions=True):
        raise RuntimeError("broken page")

    monkeypatch.setattr(pdf_module, "_convert_range", always_broken)
    pdf_module._convert_slice(str(source), str(target), False)

    text = _texts(target)
    assert "Page 1 heading" in text
    assert "Page 2 heading" in text
