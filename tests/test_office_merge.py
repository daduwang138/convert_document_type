"""P2：Word 真合并（→ 可编辑 docx）与 PPT 真合并（→ 可编辑 pptx）。

两条路径都依赖本机 Office / WPS，所以缺套件的报错分支用 monkeypatch 覆盖，
真实合并分支在本机有套件时跑实际产物断言。
"""

from __future__ import annotations

import pytest

from convert_tool.domain.exceptions import ConversionError, InvalidOperationInputError
from convert_tool.infrastructure.operations.merge import (
    merge_presentations,
    merge_word_documents,
)


def _docx(path, title: str, body: str):
    from docx import Document

    document = Document()
    document.add_heading(title, level=1)
    document.add_paragraph(body)
    document.save(path)
    return path


def _pptx(path, title: str):
    from pptx import Presentation

    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[5])
    slide.shapes.title.text = title
    presentation.save(path)
    return path


def test_word_merge_keeps_all_content_and_is_editable(tmp_path):
    first = _docx(tmp_path / "a.docx", "第一部分", "甲文档正文")
    second = _docx(tmp_path / "b.docx", "第二部分", "乙文档正文")
    out = tmp_path / "merged.docx"

    merge_word_documents([first, second], out)

    from docx import Document

    merged = Document(str(out))
    text = "\n".join(paragraph.text for paragraph in merged.paragraphs)
    assert "第一部分" in text and "甲文档正文" in text
    assert "第二部分" in text and "乙文档正文" in text
    # 每份来源之间插了分页符，保证各自从新页开始
    xml = merged.element.xml
    assert 'w:type="page"' in xml


def test_word_merge_rejects_non_word_source(tmp_path):
    other = tmp_path / "x.pdf"
    other.write_bytes(b"%PDF-1.4\n%%EOF\n")
    with pytest.raises(InvalidOperationInputError):
        merge_word_documents([other], tmp_path / "o.docx")


def test_word_merge_without_suite_reports_clearly(tmp_path, monkeypatch):
    from convert_tool.infrastructure.external import office_com

    monkeypatch.setattr(office_com.OfficeComRunner, "supports", lambda self, fmt: False)
    legacy = tmp_path / "old.doc"
    legacy.write_bytes(b"x")

    with pytest.raises(ConversionError) as error:
        merge_word_documents([legacy], tmp_path / "o.docx")
    assert "Office" in str(error.value) or "WPS" in str(error.value)


def test_ppt_merge_rejects_non_ppt_source(tmp_path):
    other = tmp_path / "x.docx"
    other.write_bytes(b"x")
    with pytest.raises(InvalidOperationInputError):
        merge_presentations([other], tmp_path / "o.pptx")


def test_ppt_merge_without_suite_reports_clearly(tmp_path, monkeypatch):
    from convert_tool.infrastructure.external import office_com

    monkeypatch.setattr(office_com, "_progid_registered", lambda progid: False)
    source = _pptx(tmp_path / "s.pptx", "标题页")

    with pytest.raises(ConversionError) as error:
        merge_presentations([source], tmp_path / "o.pptx")
    assert "PowerPoint" in str(error.value) or "WPS" in str(error.value)
