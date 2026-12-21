"""P4：Markdown → PDF（PyMuPDF Story 内置排版）。"""

from __future__ import annotations

import pymupdf
import pytest

from convert_tool.domain.exceptions import TaskCancelledError
from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.markdown_pdf import MarkdownToPdfConverter


def _ctx(source, target, *, should_abort=None) -> ConversionContext:
    return ConversionContext(
        key=ConversionKey(FileFormat("md"), FileFormat("pdf")),
        source_path=source,
        target_path=target,
        should_abort=should_abort,
    )


def test_markdown_to_pdf_keeps_cjk_text_and_structure(tmp_path):
    source = tmp_path / "a.md"
    source.write_text(
        "# 接口验证\n\n这是一段中文正文。\n\n- 第一项\n- 第二项\n\n`inline code` 与 **粗体**。\n",
        encoding="utf-8",
    )
    target = tmp_path / "a.pdf"

    MarkdownToPdfConverter().convert(_ctx(source, target))

    document = pymupdf.open(target)
    try:
        assert document.page_count == 1
        text = document[0].get_text()
        for expected in ("接口验证", "这是一段中文正文", "第一项", "第二项", "inline code", "粗体"):
            assert expected in text
    finally:
        document.close()


def test_markdown_to_pdf_paginates_long_document(tmp_path):
    source = tmp_path / "long.md"
    paragraphs = [
        f"第{i}段：这是一段用于验证分页行为的中文正文内容，重复多次以确保生成多页 PDF。"
        for i in range(1, 121)
    ]
    source.write_text("\n\n".join(paragraphs), encoding="utf-8")
    target = tmp_path / "long.pdf"

    MarkdownToPdfConverter().convert(_ctx(source, target))

    document = pymupdf.open(target)
    try:
        assert document.page_count > 1
        text = "".join(page.get_text() for page in document)
        assert "第1段" in text
        assert "第120段" in text
    finally:
        document.close()


def test_markdown_to_pdf_honors_abort(tmp_path):
    source = tmp_path / "a.md"
    source.write_text("# 标题\n\n正文。\n", encoding="utf-8")

    with pytest.raises(TaskCancelledError):
        MarkdownToPdfConverter().convert(
            _ctx(source, tmp_path / "a.pdf", should_abort=lambda: True)
        )


def test_markdown_to_pdf_is_registered():
    from convert_tool.infrastructure.converters.factory import build_converter_registry

    registry = build_converter_registry()
    key = ConversionKey(FileFormat("md"), FileFormat("pdf"))
    capability = registry.find(key)

    assert capability is not None
    assert capability.available is True


def test_markdown_to_pdf_renders_table_cells_and_borders(tmp_path):
    source = tmp_path / "table.md"
    source.write_text(
        "| 名称 | 数量 | 金额 |\n|:---|---:|---:|\n| **苹果** | 3 | 12.50 |\n| 香蕉 | 5 | 8.00 |\n",
        encoding="utf-8",
    )
    target = tmp_path / "table.pdf"

    MarkdownToPdfConverter().convert(_ctx(source, target))

    document = pymupdf.open(target)
    try:
        page = document[0]
        text = page.get_text()
        assert "名称" in text and "苹果" in text and "**" not in text
        assert "名\n称" not in text
        assert page.get_drawings()
        tables = page.find_tables().tables
        assert tables
        assert tables[0].extract()[:2] == [["名称", "数量", "金额"], ["苹果", "3", "12.50"]]
    finally:
        document.close()


def test_markdown_to_pdf_renders_local_image_and_links(tmp_path):
    pytest.importorskip("PIL")
    from PIL import Image

    Image.new("RGB", (120, 60), (0, 200, 0)).save(tmp_path / "pic.png")
    source = tmp_path / "image.md"
    source.write_text(
        "前文 [官网](https://example.com)\n\n"
        "![示意图](pic.png)\n\n"
        "[![链接图](pic.png)](https://example.com/linked)\n",
        encoding="utf-8",
    )
    target = tmp_path / "image.pdf"

    MarkdownToPdfConverter().convert(_ctx(source, target))

    document = pymupdf.open(target)
    try:
        page = document[0]
        assert len(page.get_images(full=True)) >= 1
        assert "前文" in page.get_text() and "官网" in page.get_text()
        uris = {link.get("uri") for link in page.get_links()}
        assert {"https://example.com", "https://example.com/linked"} <= uris
    finally:
        document.close()
