"""大 DOCX 分节切分与分段 Office 计页测试。"""

from __future__ import annotations

import zipfile
from pathlib import Path

from docx import Document
from docx.enum.section import WD_SECTION
from docx.oxml.ns import qn
from docx.shared import Pt


def _build_sections(path: Path, pages: int = 5, *, continuous_at: int | None = None) -> None:
    document = Document()
    for index in range(pages):
        if index:
            section_type = WD_SECTION.CONTINUOUS if index == continuous_at else WD_SECTION.NEW_PAGE
            document.add_section(section_type)
        section = document.sections[-1]
        section.page_width = Pt(600 + index * 10)
        document.add_paragraph(f"Page {index} content")
    document.save(str(path))


def test_split_docx_sections_preserves_pages_and_section_layout(tmp_path):
    from convert_tool.infrastructure.converters.docx_sections import split_docx_sections

    source = tmp_path / "five.docx"
    _build_sections(source, pages=5)
    parts = split_docx_sections(source, tmp_path / "parts", sections_per_part=2, min_sections=4)
    assert parts is not None
    assert len(parts) == 3
    page_indexes = []
    widths = []
    for part in parts:
        with zipfile.ZipFile(part) as archive:
            assert "word/document.xml" in archive.namelist()
        document = Document(str(part))
        texts = [p.text for p in document.paragraphs if p.text]
        page_indexes.extend(int(text.split()[1]) for text in texts)
        widths.extend(round(section.page_width.pt) for section in document.sections)
        # 分块末尾必须是 body 级 sectPr，而不是尾随空分节符段落。
        body = document.element.body
        children = list(body)
        assert children[-1].tag == qn("w:sectPr")
    assert page_indexes == [0, 1, 2, 3, 4]
    assert widths == [600, 610, 620, 630, 640]
    assert [len(Document(str(part)).sections) for part in parts] == [2, 2, 1]


def test_split_docx_sections_rejects_continuous_flow_layout(tmp_path):
    from convert_tool.infrastructure.converters.docx_sections import split_docx_sections

    source = tmp_path / "flow.docx"
    _build_sections(source, pages=5, continuous_at=2)
    assert (
        split_docx_sections(source, tmp_path / "parts", sections_per_part=2, min_sections=4) is None
    )


def test_split_docx_sections_rejects_small_or_broken_file(tmp_path):
    from convert_tool.infrastructure.converters.docx_sections import split_docx_sections

    source = tmp_path / "two.docx"
    _build_sections(source, pages=2)
    assert (
        split_docx_sections(source, tmp_path / "parts", sections_per_part=1, min_sections=4) is None
    )
    bad = tmp_path / "bad.docx"
    bad.write_bytes(b"not-a-zip")
    assert split_docx_sections(bad, tmp_path / "parts", min_sections=2) is None


def test_rendered_docx_page_count_sums_segmented_parts(tmp_path, monkeypatch):
    from convert_tool.infrastructure.converters import docx_sections, page_guard

    source = tmp_path / "large.docx"
    _build_sections(source, pages=5)
    real_split = docx_sections.split_docx_sections
    monkeypatch.setattr(
        docx_sections,
        "split_docx_sections",
        lambda path, folder: real_split(path, folder, sections_per_part=2, min_sections=4),
    )
    seen = []

    def fake_single(part: Path) -> int:
        seen.append(part.name)
        return 2

    monkeypatch.setattr(page_guard, "_rendered_docx_page_count_single", fake_single)
    # 5 页按每块 2 节切成 3 块，每块桩计数 2 页 -> 6 页。
    assert page_guard.rendered_docx_page_count(source) == 6
    assert len(seen) == 3


def test_rendered_docx_page_count_falls_back_when_split_unsupported(tmp_path, monkeypatch):
    from convert_tool.infrastructure.converters import page_guard

    source = tmp_path / "flow.docx"
    _build_sections(source, pages=5, continuous_at=2)
    monkeypatch.setattr(page_guard, "_rendered_docx_page_count_single", lambda _path: 5)
    assert page_guard.rendered_docx_page_count(source) == 5
