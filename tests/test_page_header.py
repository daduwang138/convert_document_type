"""页眉页脚提升 pass 的测试。"""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest
from docx import Document
from docx.shared import Pt

from convert_tool.infrastructure.converters.fidelity.page_header import (
    band_key,
    promote_page_headers,
    repeated_band_keys,
)

HEADER = "内部资料 请勿外传"
FOOTER = "某某公司合规部"


def _make_pdf(
    path: Path, pages: int, *, header: str | None = HEADER, footer: str | None = FOOTER
) -> Path:
    document = pymupdf.open()
    for index in range(pages):
        page = document.new_page()
        if header:
            page.insert_text((72, 40), header, fontname="china-s", fontsize=9)
        page.insert_text(
            (72, 120), f"第 {index + 1} 页正文内容 abc", fontname="china-s", fontsize=11
        )
        if footer:
            page.insert_text((72, 800), footer, fontname="china-s", fontsize=9)
    document.save(str(path))
    document.close()
    return path


def _make_docx(path: Path, header: str | None, footer: str | None, pages: int) -> Path:
    document = Document()
    for index in range(pages):
        if header:
            paragraph = document.add_paragraph(header)
            paragraph.runs[0].font.size = Pt(9)
        document.add_paragraph(f"第 {index + 1} 页正文内容 abc")
        if footer:
            document.add_paragraph(footer)
    document.save(str(path))
    return path


def test_repeated_band_keys_finds_header_and_footer(tmp_path: Path) -> None:
    pdf = _make_pdf(tmp_path / "src.pdf", 4)
    keys = repeated_band_keys(pdf)
    assert band_key(HEADER) in keys
    assert keys[band_key(HEADER)] == "top"
    assert keys[band_key(FOOTER)] == "bottom"


def test_promote_moves_header_and_footer_out_of_body(tmp_path: Path) -> None:
    pdf = _make_pdf(tmp_path / "src.pdf", 4)
    docx_path = _make_docx(tmp_path / "out.docx", HEADER, FOOTER, 4)

    changed = promote_page_headers(docx_path, pdf)

    assert changed == 2
    document = Document(str(docx_path))
    body = [paragraph.text for paragraph in document.paragraphs]
    assert HEADER not in body
    assert FOOTER not in body
    assert any("正文内容" in text for text in body)
    assert len([text for text in body if "正文内容" in text]) == 4
    section = document.sections[0]
    assert HEADER in "\n".join(p.text for p in section.header.paragraphs)
    assert FOOTER in "\n".join(p.text for p in section.footer.paragraphs)
    header_run = next(run for p in section.header.paragraphs for run in p.runs if run.text.strip())
    assert header_run.font.size is not None and abs(header_run.font.size.pt - 9) < 0.5


def test_single_page_document_is_untouched(tmp_path: Path) -> None:
    pdf = _make_pdf(tmp_path / "src.pdf", 2)
    docx_path = _make_docx(tmp_path / "out.docx", HEADER, FOOTER, 2)

    assert promote_page_headers(docx_path, pdf) == 0
    document = Document(str(docx_path))
    assert HEADER in [paragraph.text for paragraph in document.paragraphs]


def test_body_only_occurrence_is_kept(tmp_path: Path) -> None:
    """正文里只出现一次，说明它不是页眉而是正文句子——不能搬走。"""
    pdf = _make_pdf(tmp_path / "src.pdf", 4)
    document = Document()
    document.add_paragraph("正文内容 abc")
    document.add_paragraph(HEADER)
    for index in range(3):
        document.add_paragraph(f"第 {index + 1} 页正文内容 abc")
    docx_path = tmp_path / "out.docx"
    document.save(str(docx_path))

    promote_page_headers(docx_path, pdf)

    body = [paragraph.text for paragraph in Document(str(docx_path)).paragraphs]
    assert HEADER in body


def test_page_numbers_are_not_promoted(tmp_path: Path) -> None:
    """纯页码交给 Word 域，不做文本搬移，否则页眉里会印死一个页码。"""
    document = pymupdf.open()
    for index in range(4):
        page = document.new_page()
        page.insert_text((300, 40), str(index + 1), fontsize=9)
        page.insert_text((72, 120), f"第 {index + 1} 页正文内容 abc", fontname="china-s")
    pdf = tmp_path / "num.pdf"
    document.save(str(pdf))
    document.close()

    keys = repeated_band_keys(pdf)
    assert not any(key.isdigit() or set(key) <= {"#"} for key in keys)


def test_section_without_paragraphs(tmp_path: Path) -> None:
    pdf = _make_pdf(tmp_path / "src.pdf", 4)
    docx_path = tmp_path / "empty.docx"
    Document().save(str(docx_path))
    assert promote_page_headers(docx_path, pdf) == 0


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("内部资料 请勿外传", "内部资料请勿外传"),
        ("第 12 页", "第#页"),
        ("Abc-12", "abc#"),
    ],
)
def test_band_key_normalises(text: str, expected: str) -> None:
    assert band_key(text) == expected
