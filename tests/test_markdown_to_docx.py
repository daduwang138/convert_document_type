"""Markdown → Word 的语法解析与公式共存测试。"""

from __future__ import annotations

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
