"""Markdown → JSON（AST）与 Markdown → LaTeX：保真约束（不丢字、结构可回溯）。"""

from __future__ import annotations

import json
from pathlib import Path

from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.markdown_ast import (
    MarkdownToJsonConverter,
    MarkdownToLatexConverter,
    escape_latex,
    parse_inline,
    parse_markdown,
)

_SAMPLE = """# 转换测试

正文含 **加粗**、*斜体*、`code` 与 [链接](https://example.com/s?q=1)。

- 列表项一
- 列表项二

1. 第一步
2. 第二步

| 姓名 | 成绩 |
| :--- | ---: |
| 张三 | 91 |

```python
print("hello")
```

> 引用内容

$$E = mc^2$$
"""


def _context(source: Path, target: Path, target_format: str) -> ConversionContext:
    return ConversionContext(
        ConversionKey(FileFormat(source.suffix.lstrip(".")), FileFormat(target_format)),
        source,
        target,
    )


def test_parse_blocks_keeps_order_and_line_numbers():
    blocks = parse_markdown(_SAMPLE)
    assert [block.kind for block in blocks] == [
        "heading",
        "paragraph",
        "list",
        "list",
        "table",
        "code",
        "quote",
        "math",
    ]
    assert blocks[0].line == 1
    assert blocks[1].line == 3
    assert [block.line for block in blocks] == sorted(block.line for block in blocks)


def test_parse_inline_splits_spans():
    spans = parse_inline("前 **粗** 后 `代码` 与 [链接](https://a.example/x)")
    assert [span.kind for span in spans] == ["text", "strong", "text", "code", "text", "link"]
    link = spans[-1]
    assert (link.text, link.href) == ("链接", "https://a.example/x")


def test_table_captures_alignment_and_rows():
    table = next(block for block in parse_markdown(_SAMPLE) if block.kind == "table")
    assert table.header == ["姓名", "成绩"]
    assert table.aligns == ["left", "right"]
    assert table.rows == [["张三", "91"]]


def test_json_output_is_valid_and_round_trips_text(tmp_path):
    source = tmp_path / "sample.md"
    source.write_text(_SAMPLE, encoding="utf-8")
    out = tmp_path / "sample.json"

    MarkdownToJsonConverter().convert(_context(source, out, "json"))
    payload = json.loads(out.read_text(encoding="utf-8"))

    assert payload["block_count"] == len(payload["blocks"]) == 8
    assert payload["source"] == "sample.md"
    types = [block["type"] for block in payload["blocks"]]
    assert types[0] == "heading" and payload["blocks"][0]["level"] == 1
    assert "加粗" in payload["blocks"][1]["text"]
    assert payload["blocks"][4]["header"] == ["姓名", "成绩"]
    assert payload["blocks"][5]["lang"] == "python"
    assert payload["blocks"][7]["text"] == "E = mc^2"


def test_latex_output_escapes_and_passes_math_through(tmp_path):
    source = tmp_path / "sample.md"
    source.write_text("# 标题\n\n## 小节\n\n折扣 5% & 变量 a_b，公式 $x^2$\n", encoding="utf-8")
    out = tmp_path / "sample.tex"

    MarkdownToLatexConverter().convert(_context(source, out, "latex"))
    text = out.read_text(encoding="utf-8")

    assert r"\documentclass[UTF8]{ctexart}" in text  # 有中文就走 ctex
    assert r"\subsection{小节}" in text
    assert r"5\% \& 变量 a\_b" in text
    assert "$x^2$" in text  # 行内公式原样透传，不被转义
    assert text.rstrip().endswith(r"\end{document}")


def test_latex_uses_title_once(tmp_path):
    source = tmp_path / "sample.md"
    source.write_text("# 唯一标题\n\n正文\n", encoding="utf-8")
    out = tmp_path / "sample.tex"

    MarkdownToLatexConverter().convert(_context(source, out, "latex"))
    text = out.read_text(encoding="utf-8")

    assert r"\title{唯一标题}" in text
    assert r"\section{唯一标题}" not in text


def test_list_continuation_preserves_inline_formatting():
    source = "- **粗体** 第一行\n  续行含 *斜体* 与 `code`\n- 第二项\n"
    blocks = parse_markdown(source)
    list_block = next(block for block in blocks if block.kind == "list")
    assert len(list_block.inlines) == 2
    first = list_block.inlines[0]
    kinds = [span.kind for span in first]
    assert "strong" in kinds
    assert "em" in kinds
    assert "code" in kinds
    assert any(
        "第一行" in span.text and "续行含" in span.text for span in first if span.kind == "text"
    )
    assert list_block.inlines[1][0].text == "第二项"


def test_latex_structure_for_lists_tables_and_code(tmp_path):
    source = tmp_path / "sample.md"
    source.write_text(_SAMPLE, encoding="utf-8")
    out = tmp_path / "sample.tex"

    MarkdownToLatexConverter().convert(_context(source, out, "latex"))
    text = out.read_text(encoding="utf-8")

    assert r"\begin{itemize}" in text and r"\begin{enumerate}" in text
    assert r"\begin{tabular}{lr}" in text and r"\toprule" in text
    assert r"\begin{verbatim}" in text
    assert r"\[" in text and "E = mc^2" in text


def test_escape_latex_covers_all_special_chars():
    raw = "&%#_${}~^" + "\\"
    assert escape_latex(raw) == (
        r"\&\%\#\_\$\{\}\textasciitilde{}\textasciicircum{}\textbackslash{}"
    )


def test_latex_target_lands_on_tex_suffix():
    assert FileFormat("tex") == FileFormat("latex") == FileFormat("ltx")
    assert FileFormat("latex").extension == ".tex"


def test_parse_multiline_display_math_block():
    blocks = parse_markdown("$$\n\\sum_{i=1}^{n} x_i\n$$\n\n$$y = 1")
    assert [block.kind for block in blocks] == ["math", "math"]
    assert blocks[0].text == "\\sum_{i=1}^{n} x_i"
    assert blocks[1].text == "y = 1"


def test_inline_images_links_and_unsafe_sources():
    spans = parse_inline("前![图](a.png)中[![链](b.png)](https://x.example)")
    assert [span.kind for span in spans] == ["text", "image", "text", "image"]
    assert (spans[1].text, spans[1].href) == ("图", "a.png")
    assert (spans[3].text, spans[3].href, spans[3].target) == ("链", "b.png", "https://x.example")

    from convert_tool.infrastructure.converters.markup import markdown_to_html

    html = markdown_to_html(
        "![图](a.png)\n\n![坏](javascript:alert)\n\n[![链](b.png)](https://x.example)\n"
    )
    assert '<img src="a.png" alt="图">' in html
    assert '<a href="https://x.example"><img src="b.png" alt="链"></a>' in html
    assert "javascript:" not in html


def test_commonmark_constructs_setext_nested_strike_titles_and_breaks():
    from convert_tool.infrastructure.converters.markup import markdown_to_html

    source = (
        "Setext Heading\n==============\n\n"
        "Sub heading\n-----------\n\n"
        "- outer\n  - inner\n  - inner2\n- outer2\n\n"
        "1. first\n2. second\n\n"
        "~~strike~~ and **bold**\n\n"
        '[link](https://example.com "title")\n\n'
        '![img](pic.png "caption")\n\n'
        "line one  \nline two\n"
    )
    blocks = parse_markdown(source)
    assert [(b.kind, getattr(b, "level", 0), getattr(b, "text", "")) for b in blocks[:2]] == [
        ("heading", 1, "Setext Heading"),
        ("heading", 2, "Sub heading"),
    ]
    nested = next(block for block in blocks if block.kind == "list")
    assert nested.list_depths == [0, 1, 1, 0]
    assert nested.list_ordered == [False, False, False, False]
    strike_paragraph = next(
        block for block in blocks if block.kind == "paragraph" and "strike" in block.text
    )
    assert any(span.kind == "strike" for span in strike_paragraph.inlines[0])
    link_paragraph = next(
        block for block in blocks if block.kind == "paragraph" and "link" in block.text
    )
    assert link_paragraph.inlines[0][0].title == "title"
    image_paragraph = next(
        block for block in blocks if block.kind == "paragraph" and "img" in block.text
    )
    assert image_paragraph.inlines[0][0].title == "caption"
    break_paragraph = next(block for block in blocks if "line one" in block.text)
    assert [span.kind for span in break_paragraph.inlines[0]] == ["text", "br", "text"]

    html = markdown_to_html(source)
    assert "<h1>Setext Heading</h1>" in html and "<h2>Sub heading</h2>" in html
    assert "<ul><li>outer<ul><li>inner</li><li>inner2</li></ul></li><li>outer2</li></ul>" in html
    assert "<s>strike</s>" in html
    assert '<a href="https://example.com" title="title">link</a>' in html
    assert '<img src="pic.png" alt="img" title="caption">' in html
    assert "<p>line one<br>line two</p>" in html


def test_latex_renders_strike_break_and_nested_lists(tmp_path):
    source = tmp_path / "nested.md"
    source.write_text("- outer\n  - inner\n- ~~old~~\n\nline one  \nline two\n", encoding="utf-8")
    out = tmp_path / "nested.tex"
    MarkdownToLatexConverter().convert(_context(source, out, "latex"))
    text = out.read_text(encoding="utf-8")
    assert r"\usepackage[normalem]{ulem}" in text
    assert r"\begin{itemize}" in text and r"\end{itemize}" in text
    assert r"\sout{old}" in text
    assert r"\newline{}" in text


def test_gfm_task_lists_and_raw_html_escaping():
    from convert_tool.infrastructure.converters.markup import markdown_to_html

    blocks = parse_markdown("- [x] done\n- [ ] todo\n")
    assert blocks[0].list_tasks == ["checked", "unchecked"]
    html = markdown_to_html("- [x] done\n- [ ] todo\n\n<script>alert(1)</script>\n")
    assert "☑" in html and "☐" in html and "done" in html and "todo" in html
    assert "<script" not in html.lower()
    assert "&lt;script&gt;" in html


def test_gfm_autolinks_angle_bare_and_www():
    from convert_tool.infrastructure.converters.markup import markdown_to_html

    html = markdown_to_html(
        "<https://example.com>\n\n访问 https://example.com/a?b=1。即可，或 www.example.com\n"
    )
    assert '<a href="https://example.com">https://example.com</a>' in html
    assert '<a href="https://example.com/a?b=1">https://example.com/a?b=1</a>。即可' in html
    assert '<a href="http://www.example.com">www.example.com</a>' in html
