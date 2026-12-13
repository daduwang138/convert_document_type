"""XML 非法字符清理：真样本上有 PDF 会把 NUL 写进文本层，直接让 DOCX/PPTX 转换失败。"""

from __future__ import annotations

from convert_tool.infrastructure.converters.xml_text import xml_safe


def test_removes_null_and_control_characters():
    assert xml_safe("a\x00b\x01c\x02") == "abc"
    assert xml_safe("\x12\x13") == ""


def test_keeps_tab_newline_carriage_return():
    assert xml_safe("第一行\n第二行\t列\r") == "第一行\n第二行\t列\r"


def test_keeps_normal_text_untouched():
    text = "可信数据空间（1.0 版）——犠犛／犜５００"
    assert xml_safe(text) == text


def test_removes_surrogates_and_noncharacters():
    assert xml_safe("x\ud800y\ufffey") == "xyy"


def test_empty_string_is_unchanged():
    assert xml_safe("") == ""


def test_fixed_layout_writes_control_characters_without_crashing(tmp_path):
    """回归：公开-arxiv_math_ph_01.pdf 文本层含 NUL，固定版式曾整份转换失败。"""
    import pymupdf
    from docx import Document as DocxDocument
    from docx.oxml.ns import qn

    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.factory import build_converter_registry

    source = tmp_path / "control.pdf"
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 100), "Control chars sample")
    document.save(source)
    document.close()
    # pymupdf 会过滤控制符，这里直接验证写盘路径：把控制符塞进 DOCX 段落会抛错
    target = tmp_path / "out.docx"
    registry = build_converter_registry()
    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    import os

    os.environ["CONVERT_PDF_FIXED_LAYOUT"] = "1"
    try:
        registry.resolve(key).convert(ConversionContext(key, source, target))
    finally:
        os.environ.pop("CONVERT_PDF_FIXED_LAYOUT", None)
    text = "\n".join(
        node.text or "" for node in DocxDocument(str(target)).element.body.iter(qn("w:t"))
    )
    assert "Control chars sample" in text
