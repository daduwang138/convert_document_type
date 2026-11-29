"""pdf → docx 的通用版式修复：窄栏缩进、段内硬换行、误判居中。"""

from __future__ import annotations

import docx
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt

from convert_tool.infrastructure.converters.docx_layout import normalize_layout


def _document_with(paragraph_builder):
    document = docx.Document()
    paragraph_builder(document)
    return document


def test_narrow_right_indent_is_cleared_for_body_text(tmp_path):
    path = tmp_path / "narrow.docx"

    def build(document):
        paragraph = document.add_paragraph(
            "双栏排版用于对照阅读，左栏与右栏各自连续排版，阅读顺序为先左后右。"
        )
        paragraph.paragraph_format.right_indent = Pt(230)

    _document_with(build).save(str(path))
    assert normalize_layout(path) == 1
    assert docx.Document(str(path)).paragraphs[0].paragraph_format.right_indent == Pt(0)


def test_normal_indent_is_kept(tmp_path):
    path = tmp_path / "normal.docx"

    def build(document):
        paragraph = document.add_paragraph("这是页边距内的正常段落，左右缩进都为零。")
        paragraph.paragraph_format.right_indent = Pt(0)

    _document_with(build).save(str(path))
    assert normalize_layout(path) == 0


def test_inner_hard_break_is_dropped_and_text_reflows(tmp_path):
    path = tmp_path / "br.docx"

    def build(document):
        paragraph = document.add_paragraph()
        run = paragraph.add_run("双栏排版用于对照阅读，左栏与右栏")
        run.add_break()
        run.add_text("各自连续排版，阅读顺序为先左后右，这一段用来观察阅读顺序是否被打乱。")

    _document_with(build).save(str(path))
    assert normalize_layout(path) == 1
    assert docx.Document(str(path)).paragraphs[0].text == (
        "双栏排版用于对照阅读，左栏与右栏各自连续排版，阅读顺序为先左后右，"
        "这一段用来观察阅读顺序是否被打乱。"
    )


def test_break_after_sentence_end_is_kept(tmp_path):
    path = tmp_path / "sentence.docx"

    def build(document):
        paragraph = document.add_paragraph()
        run = paragraph.add_run("这一段用于观察转换后阅读顺序是否被打乱。")
        run.add_break()
        run.add_text("第 2 项需求说明：支持批量上传与队列化处理。")

    _document_with(build).save(str(path))
    assert normalize_layout(path) == 0
    assert "\n" in docx.Document(str(path)).paragraphs[0].text


def test_long_centered_body_text_is_left_aligned(tmp_path):
    path = tmp_path / "centered.docx"

    def build(document):
        paragraph = document.add_paragraph(
            "本项目建设面向教学场景的文档格式转换平台，覆盖常见格式之间的互转，并提供辅助能力。"
        )
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        caption = document.add_paragraph("表 1 材料清单")
        caption.alignment = WD_ALIGN_PARAGRAPH.CENTER

    _document_with(build).save(str(path))
    assert normalize_layout(path) == 1
    paragraphs = docx.Document(str(path)).paragraphs
    assert paragraphs[0].alignment == WD_ALIGN_PARAGRAPH.LEFT
    assert paragraphs[1].alignment == WD_ALIGN_PARAGRAPH.CENTER
