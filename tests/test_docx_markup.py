"""Word → Markdown / HTML（P3）。"""

from __future__ import annotations

import docx
import pytest

from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.docx_markup import (
    DocxToHtmlConverter,
    DocxToMarkdownConverter,
    docx_to_html,
    docx_to_markdown,
)


def _document():
    document = docx.Document()
    document.add_heading("第一章 概述", level=1)
    document.add_heading("1.1 背景", level=2)
    paragraph = document.add_paragraph()
    paragraph.add_run("这是")
    bold = paragraph.add_run("加粗")
    bold.bold = True
    italic = paragraph.add_run("斜体")
    italic.italic = True
    paragraph.add_run("正文。")
    document.add_paragraph("要点一", style="List Bullet")
    document.add_paragraph("要点二", style="List Bullet")
    document.add_paragraph("步骤一", style="List Number")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "项目"
    table.cell(0, 1).text = "数量"
    table.cell(1, 0).text = "论文"
    table.cell(1, 1).text = "3"
    document.add_paragraph("结尾段落")
    return document


def test_markdown_keeps_structure():
    text = docx_to_markdown(_document())

    assert "# 第一章 概述" in text
    assert "## 1.1 背景" in text
    assert "这是**加粗***斜体*正文。" in text
    assert "- 要点一" in text and "- 要点二" in text
    assert "1. 步骤一" in text
    assert "| 项目 | 数量 |" in text
    assert "| --- | --- |" in text
    assert "| 论文 | 3 |" in text
    assert "结尾段落" in text
    # 无序转有序、列表转表格之间必须有空行，否则 Markdown 会把它们并成一个列表
    assert "- 要点二\n\n1. 步骤一" in text
    assert "1. 步骤一\n\n| 项目 |" in text


def test_markdown_escapes_special_characters():
    document = docx.Document()
    document.add_paragraph("a*b_c[d]")

    text = docx_to_markdown(document)

    assert "a\\*b\\_c\\[d\\]" in text


def test_html_keeps_structure_and_escapes():
    html = docx_to_html(_document(), title="测试文档")

    assert "<title>测试文档</title>" in html
    assert "<h1>第一章 概述</h1>" in html
    assert "<h2>1.1 背景</h2>" in html
    assert "<strong>加粗</strong>" in html
    assert "<em>斜体</em>" in html
    assert "<ul>" in html and "<li>要点一</li>" in html
    assert "<ol>" in html and "<li>步骤一</li>" in html
    assert "<th>项目</th>" in html and "<td>论文</td>" in html
    assert '<meta charset="utf-8" />' in html


def test_html_escapes_markup_in_text():
    document = docx.Document()
    document.add_paragraph("5 < 6 & 7 > 3")

    html = docx_to_html(document)

    assert "5 &lt; 6 &amp; 7 &gt; 3" in html


def test_converters_write_utf8_files(tmp_path):
    from convert_tool.infrastructure.converters.contracts import ConversionContext

    source = tmp_path / "in.docx"
    _document().save(source)

    md_path = tmp_path / "out.md"
    DocxToMarkdownConverter().convert(
        ConversionContext(
            key=ConversionKey(FileFormat("docx"), FileFormat("md")),
            source_path=source,
            target_path=md_path,
        )
    )
    assert "第一章 概述" in md_path.read_text(encoding="utf-8")

    html_path = tmp_path / "out.html"
    DocxToHtmlConverter().convert(
        ConversionContext(
            key=ConversionKey(FileFormat("docx"), FileFormat("html")),
            source_path=source,
            target_path=html_path,
        )
    )
    assert "<h1>" in html_path.read_text(encoding="utf-8")


def test_registered_and_available():
    from convert_tool.infrastructure.converters.factory import build_converter_registry

    registry = build_converter_registry()
    keys = {item.key for item in registry.capabilities()}
    assert ConversionKey(FileFormat("docx"), FileFormat("md")) in keys
    assert ConversionKey(FileFormat("docx"), FileFormat("html")) in keys

    capability = next(
        item
        for item in registry.capabilities()
        if item.key == ConversionKey(FileFormat("docx"), FileFormat("md"))
    )
    assert capability.available is True
    assert "Markdown" in capability.label


def test_broken_docx_reports_conversion_error(tmp_path):
    from convert_tool.domain.exceptions import ConversionError
    from convert_tool.infrastructure.converters.contracts import ConversionContext

    broken = tmp_path / "broken.docx"
    broken.write_bytes(b"not a docx")

    with pytest.raises(ConversionError):
        DocxToMarkdownConverter().convert(
            ConversionContext(
                key=ConversionKey(FileFormat("docx"), FileFormat("md")),
                source_path=broken,
                target_path=tmp_path / "out.md",
            )
        )


def test_markdown_and_html_keep_hyperlinks_and_inline_images(tmp_path):
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from PIL import Image

    image_path = tmp_path / "pic.png"
    Image.new("RGB", (40, 30), (0, 180, 0)).save(image_path)
    document = docx.Document()
    paragraph = document.add_paragraph("前文 ")
    relationship_id = paragraph.part.relate_to(
        "https://example.com/a", RT.HYPERLINK, is_external=True
    )
    hyperlink = OxmlElement("w:hyperlink")
    hyperlink.set(qn("r:id"), relationship_id)
    run = OxmlElement("w:r")
    text_node = OxmlElement("w:t")
    text_node.text = "官网"
    run.append(text_node)
    hyperlink.append(run)
    paragraph._p.append(hyperlink)
    paragraph.add_run("，图片：")
    paragraph.add_run().add_picture(str(image_path))
    document.inline_shapes[0]._inline.docPr.set("descr", "示意图")
    unsafe_paragraph = document.add_paragraph()
    unsafe_id = unsafe_paragraph.part.relate_to("javascript:alert", RT.HYPERLINK, is_external=True)
    unsafe_link = OxmlElement("w:hyperlink")
    unsafe_link.set(qn("r:id"), unsafe_id)
    unsafe_run = OxmlElement("w:r")
    unsafe_text = OxmlElement("w:t")
    unsafe_text.text = "危险链接"
    unsafe_run.append(unsafe_text)
    unsafe_link.append(unsafe_run)
    unsafe_paragraph._p.append(unsafe_link)

    markdown = docx_to_markdown(document)
    assert "前文 [官网](https://example.com/a)，图片：" in markdown
    assert "![示意图](data:image/png;base64," in markdown
    assert "javascript:" not in markdown
    assert "危险链接" in markdown

    html = docx_to_html(document, title="链接与图片")
    assert '<a href="https://example.com/a">官网</a>' in html
    assert '<img src="data:image/png;base64,' in html and 'alt="示意图"' in html
    assert "javascript:" not in html
    assert "危险链接" in html
