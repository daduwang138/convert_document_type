"""PDF 文本替换：参数校验与替换行为。"""

from __future__ import annotations

import json

import pymupdf
import pytest

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.operations.params import EditTextParams
from convert_tool.infrastructure.operations.security import edit_pdf_text


def _source(path):
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 100), "甲方：张三", fontsize=12, fontname="china-s")
    page.insert_text((72, 140), "Invoice No: INV-2024-001", fontsize=11)
    document.save(str(path))
    document.close()


def _text(path) -> str:
    document = pymupdf.open(str(path))
    try:
        return document[0].get_text("text")
    finally:
        document.close()


def test_edit_text_replaces_and_preserves_text_layer(tmp_path):
    source = tmp_path / "source.pdf"
    _source(source)
    target = tmp_path / "out.pdf"

    edit_pdf_text(
        [source],
        target,
        {"replacements": json.dumps([{"old": "张三", "new": "李四"}], ensure_ascii=False)},
    )

    text = _text(target)
    assert "张三" not in text
    assert "李四" in text


def test_edit_text_inherits_original_font_size(tmp_path):
    source = tmp_path / "source.pdf"
    _source(source)
    target = tmp_path / "out.pdf"
    edit_pdf_text(
        [source],
        target,
        {"replacements": json.dumps([{"old": "张三", "new": "李四"}], ensure_ascii=False)},
    )

    document = pymupdf.open(str(target))
    try:
        spans = [
            span
            for block in document[0].get_text("dict")["blocks"]
            for line in block.get("lines", [])
            for span in line.get("spans", [])
        ]
    finally:
        document.close()
    new_span = next(span for span in spans if span["text"].strip() == "李四")
    assert abs(new_span["size"] - 12.0) <= 0.1


def test_edit_text_raises_when_nothing_matched(tmp_path):
    source = tmp_path / "source.pdf"
    _source(source)
    with pytest.raises(InvalidOperationInputError):
        edit_pdf_text(
            [source],
            tmp_path / "out.pdf",
            {"replacements": json.dumps([{"old": "不存在", "new": "x"}], ensure_ascii=False)},
        )


@pytest.mark.parametrize(
    "payload",
    [
        "",
        "not json",
        "{}",
        "[]",
        json.dumps([{"old": "", "new": "x"}]),
        json.dumps(["plain"]),
    ],
)
def test_edit_text_params_validation(payload):
    with pytest.raises(InvalidOperationInputError):
        EditTextParams.from_mapping({"replacements": payload})


def test_edit_text_params_accepts_empty_new():
    params = EditTextParams.from_mapping({"replacements": json.dumps([{"old": "a", "new": ""}])})
    assert params.replacements == (("a", ""),)
