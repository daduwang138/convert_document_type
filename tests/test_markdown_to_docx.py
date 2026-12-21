"""Markdown → Word 的语法解析与公式共存测试。"""

from __future__ import annotations

import zipfile

import pytest

from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.text import TextToDocxConverter

SOURCE = """# 标题一
## 标题二

普通段落含 **加粗** 和 *斜体* 与 `代码`。

- 列表项A
- 列表项B

1. 第一项
2. 第二项
"""


def _convert(tmp_path, name: str, text: str, source_format: str):
    source = tmp_path / name
    source.write_text(text, encoding="utf-8")
    target = tmp_path / "out.docx"
    TextToDocxConverter().convert(
        ConversionContext(
            key=ConversionKey(FileFormat(source_format), FileFormat("docx")),
            source_path=source,
            target_path=target,
        )
    )
    from docx import Document

    return Document(str(target))


def test_markdown_headings_become_word_headings(tmp_path):
    document = _convert(tmp_path, "source.md", SOURCE, "md")
    headings = [
        (p.style.name, p.text) for p in document.paragraphs if p.style.name.startswith("Heading")
    ]
    assert headings == [("Heading 1", "标题一"), ("Heading 2", "标题二")]


def test_markdown_lists_become_word_lists(tmp_path):
    document = _convert(tmp_path, "source.md", SOURCE, "md")
    bullets = [p.text for p in document.paragraphs if p.style.name == "List Bullet"]
    numbers = [p.text for p in document.paragraphs if p.style.name == "List Number"]
    assert bullets == ["列表项A", "列表项B"]
    assert numbers == ["第一项", "第二项"]


def test_markdown_inline_styles_become_runs(tmp_path):
    document = _convert(tmp_path, "source.md", SOURCE, "md")
    paragraph = next(p for p in document.paragraphs if "加粗" in p.text)
    assert any(run.text == "加粗" and run.bold for run in paragraph.runs)
    assert any(run.text == "斜体" and run.italic for run in paragraph.runs)
    assert any(run.text == "代码" and run.font.name == "Consolas" for run in paragraph.runs)
    assert "`" not in paragraph.text
    assert "**" not in paragraph.text


def test_plain_txt_keeps_markdown_syntax_literal(tmp_path):
    """txt 源不应解析 Markdown 语法——保持历史行为。"""
    document = _convert(tmp_path, "source.txt", SOURCE, "txt")
    assert any(p.text.startswith("# 标题一") for p in document.paragraphs)
    assert all(not p.style.name.startswith("Heading") for p in document.paragraphs)


def test_formula_in_markdown_heading_still_uses_omml(tmp_path):
    """公式识别优先于 Markdown 标题解析（回归 OMML 链）。"""
    document = _convert(tmp_path, "source.md", "# E = mc^2 ± 2\n", "md")
    assert document.paragraphs
    assert any("mc" in p.text or p._p.xml.find("oMath") >= 0 for p in document.paragraphs)


def test_markdown_table_becomes_word_table_with_header(tmp_path):
    document = _convert(
        tmp_path,
        "table.md",
        "| 项目 | 数量 | 金额 |\n|:---|---:|---:|\n| **苹果** | 3 | 12.50 |\n| 香蕉 | 5 | 8.00 |\n",
        "md",
    )
    assert len(document.tables) == 1
    table = document.tables[0]
    assert table.style.name == "Table Grid"
    assert [[cell.text for cell in row.cells] for row in table.rows] == [
        ["项目", "数量", "金额"],
        ["苹果", "3", "12.50"],
        ["香蕉", "5", "8.00"],
    ]
    header = table.rows[0].cells[0].paragraphs[0]
    assert header.runs and all(run.bold for run in header.runs)
    assert "w:tblHeader" in table.rows[0]._tr.xml
    assert "w:shd" in table.rows[0].cells[0]._tc.xml


def test_markdown_code_quote_rule_and_links(tmp_path):
    source = (
        "> 引用第一行\n> 引用第二行\n\n"
        "```python\nE = mc^2 ± 2\nprint('hi')\n```\n\n"
        "[官网](https://example.com/a) 与 [坏链接](javascript:alert(1))\n\n---\n"
    )
    document = _convert(tmp_path, "blocks.md", source, "md")
    quote = next(p for p in document.paragraphs if p.text.startswith("引用第一行"))
    assert quote.style.name == "Quote"
    assert "引用第二行" in quote.text

    code = next(p for p in document.paragraphs if "print('hi')" in p.text)
    assert code.runs[0].font.name == "Consolas"
    assert "E = mc^2 ± 2" in code.text
    assert "oMath" not in code._p.xml

    link_paragraph = next(p for p in document.paragraphs if "官网" in p.text)
    assert "官网" in link_paragraph.text and "坏链接" in link_paragraph.text
    assert "w:hyperlink" in link_paragraph._p.xml
    with zipfile.ZipFile(tmp_path / "out.docx") as archive:
        rels = archive.read("word/_rels/document.xml.rels").decode("utf-8")
    assert "https://example.com/a" in rels
    assert "javascript:" not in rels
    assert any("w:pBdr" in p._p.xml for p in document.paragraphs)


def test_markdown_inline_and_block_math_become_omml(tmp_path):
    document = _convert(
        tmp_path,
        "math.md",
        "行内公式 $x_i^2 + \\frac{a}{b}$ 保留正文。\n\n$$\n\\sum_{i=1}^{n} x_i\n$$\n",
        "md",
    )
    paragraph = next(p for p in document.paragraphs if "行内公式" in p.text)
    assert "oMath" in paragraph._p.xml
    assert "x_i^2" not in paragraph.text
    assert any("oMathPara" in p._p.xml for p in document.paragraphs)


def test_markdown_formula_inside_code_fence_stays_literal(tmp_path):
    document = _convert(
        tmp_path,
        "fence.md",
        "```\nE = mc^2 ± 2 / x_i = y_1 ± 3\n```\n",
        "md",
    )
    paragraph = next(p for p in document.paragraphs if "E = mc^2" in p.text)
    assert "oMath" not in paragraph._p.xml
    assert paragraph.runs[0].font.name == "Consolas"


def test_markdown_embeds_local_image_and_degrades_remote(tmp_path):
    pytest.importorskip("PIL")
    from PIL import Image

    Image.new("RGB", (120, 60), (0, 200, 0)).save(tmp_path / "pic.png")
    document = _convert(
        tmp_path,
        "image.md",
        "![本地图](pic.png)\n\n![远程图](https://example.com/a.png)\n\n![坏路径](missing.png)\n",
        "md",
    )
    assert len(document.inline_shapes) == 1
    texts = [paragraph.text for paragraph in document.paragraphs]
    assert any("远程图" in text for text in texts)
    assert any("坏路径" in text for text in texts)


def test_markdown_strike_break_and_nested_lists_render_in_word(tmp_path):
    document = _convert(
        tmp_path,
        "extras.md",
        "~~旧内容~~ 新内容\n\n第一行  \n第二行\n\n- 外层\n  - 内层\n",
        "md",
    )
    strike = next(p for p in document.paragraphs if "旧内容" in p.text)
    assert any(run.text == "旧内容" and run.font.strike for run in strike.runs)
    lines = next(p for p in document.paragraphs if "第一行" in p.text)
    assert "第一行\n第二行" in lines.text
    paragraphs = document.paragraphs
    outer_index = next(i for i, p in enumerate(paragraphs) if p.text == "外层")
    inner = paragraphs[outer_index + 1]
    assert inner.text == "内层" and inner.style.name == "List Bullet"
    assert inner.paragraph_format.left_indent is not None
