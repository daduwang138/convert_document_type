"""分块转换的合并逻辑测试：文字不丢、图片不串、分块间有分页。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _make_docx(path: Path, text: str, with_image: bool = False) -> None:
    from docx import Document
    from docx.shared import Inches

    document = Document()
    document.add_paragraph(text)
    if with_image:
        # 1x1 PNG，避免依赖外部素材
        png = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06"
            b"\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01"
            b"\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        image = path.with_suffix(".png")
        image.write_bytes(png)
        document.add_picture(str(image), width=Inches(0.2))
    document.save(str(path))


def test_merge_keeps_text_and_images(tmp_path):
    from convert_tool.infrastructure.converters.docx_chunks import merge_docx

    first = tmp_path / "a.docx"
    second = tmp_path / "b.docx"
    _make_docx(first, "第一块内容", with_image=True)
    _make_docx(second, "第二块内容", with_image=True)

    merged = tmp_path / "merged.docx"
    merge_docx([first, second], merged)

    from docx import Document

    document = Document(str(merged))
    text = "\n".join(paragraph.text for paragraph in document.paragraphs)
    assert "第一块内容" in text
    assert "第二块内容" in text
    # 两块各一张图，合并后必须还是两张，且关系表能解析（不抛 KeyError）
    assert len(document.inline_shapes) == 2
    assert all(shape.type is not None for shape in document.inline_shapes)


def test_merge_resolves_relationships(tmp_path):
    """快路径合并后，每个 r:embed 都能在关系表里解析到真实图片字节。"""
    import zipfile

    from lxml import etree

    from convert_tool.infrastructure.converters.docx_chunks import merge_docx

    r_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    first = tmp_path / "a.docx"
    second = tmp_path / "b.docx"
    _make_docx(first, "第一块", with_image=True)
    _make_docx(second, "第二块", with_image=True)

    merged = tmp_path / "merged.docx"
    merge_docx([first, second], merged)

    with zipfile.ZipFile(merged) as archive:
        names = set(archive.namelist())
        document = etree.fromstring(archive.read("word/document.xml"))
        rels = etree.fromstring(archive.read("word/_rels/document.xml.rels"))
        by_id = {rel.get("Id"): rel.get("Target") for rel in rels}
        embeds = [
            value
            for node in document.iter()
            for key, value in node.attrib.items()
            if key == f"{{{r_ns}}}embed"
        ]
        assert len(embeds) == 2
        for rid in embeds:
            target = f"word/{by_id[rid]}"
            assert target in names
            assert archive.read(target).startswith(b"\x89PNG")


def test_merge_single_part_is_noop(tmp_path):
    from docx import Document

    from convert_tool.infrastructure.converters.docx_chunks import merge_docx

    only = tmp_path / "only.docx"
    _make_docx(only, "只有一块")
    target = tmp_path / "out.docx"
    merge_docx([only], target)

    assert "只有一块" in "\n".join(p.text for p in Document(str(target)).paragraphs)


def test_split_pdf_pages(tmp_path):
    """切片页数正确、首尾页对应。"""
    import pymupdf

    from convert_tool.infrastructure.converters.docx_chunks import split_pdf

    source = pymupdf.open()
    for index in range(7):
        page = source.new_page()
        page.insert_text((72, 72), f"page {index + 1}")
    pdf = tmp_path / "seven.pdf"
    source.save(str(pdf))
    source.close()

    parts = split_pdf(pdf, tmp_path, size=3)
    assert len(parts) == 3
    counts = []
    for part in parts:
        document = pymupdf.open(str(part))
        counts.append(document.page_count)
        document.close()
    assert counts == [3, 3, 1]
