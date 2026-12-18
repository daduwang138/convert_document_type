"""浮动图与图注归属回归测试。

覆盖 `restore_image_position` 的新行为：
1. 单页浮动图：图片 + 图注作为整体放在纵向环绕文字之后、图注下方正文之前；
2. 多页文档中图在第二页：仍能按源页坐标配对并归位；
3. 多页各一张图：每张图都与自己的图注紧邻，并放在各自环绕文字之后；
4. 无图注浮动图继续走旧逻辑（由 `test_eval_layout_fidelity` 覆盖）。
"""

from __future__ import annotations

from pathlib import Path

import pytest


def _make_pdf(path: Path, mode: str) -> None:
    pymupdf = pytest.importorskip("pymupdf")
    document = pymupdf.open()
    if mode in {"second_page", "two_figures"}:
        if mode == "second_page":
            page = document.new_page(width=595, height=842)
            page.insert_text(
                (50, 100), "Page one ordinary paragraph text for context.", fontsize=11
            )
        else:
            for index in range(2):
                page = document.new_page(width=595, height=842)
                for row in range(3):
                    page.insert_text(
                        (50, 100 + row * 60),
                        f"Page {index + 1} left paragraph {row + 1} overlaps figure.",
                        fontsize=10,
                    )
                pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 120, 160))
                pixmap.set_rect(pixmap.irect, (200, 215, 235))
                page.insert_image(pymupdf.Rect(360, 90, 480, 250), stream=pixmap.tobytes("png"))
                page.insert_text(
                    (360, 270), f"Figure {index + 1}. Sample caption {index + 1}.", fontsize=9
                )
                page.insert_text((50, 400), f"Page {index + 1} below paragraph.", fontsize=11)
            document.save(str(path))
            document.close()
            return
    page = document.new_page(width=595, height=842)
    for row in range(3):
        page.insert_text(
            (50, 100 + row * 60),
            f"Left paragraph {row + 1} overlaps or sits beside the figure.",
            fontsize=10,
        )
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 120, 160))
    pixmap.set_rect(pixmap.irect, (200, 215, 235))
    page.insert_image(pymupdf.Rect(360, 90, 480, 250), stream=pixmap.tobytes("png"))
    page.insert_text((360, 270), "Figure 1. Sample floating figure caption.", fontsize=9)
    page.insert_text((50, 400), "Paragraph below the figure block.", fontsize=11)
    document.save(str(path))
    document.close()


def _convert_without_page_guard(source: Path, target: Path) -> None:
    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.pdf import PdfToDocxConverter

    converter = PdfToDocxConverter()
    converter._enforce_page_count = lambda *args, **kwargs: None
    converter.convert(
        ConversionContext(
            key=ConversionKey(FileFormat("pdf"), FileFormat("docx")),
            source_path=source,
            target_path=target,
        )
    )


def _paragraph_sequence(path: Path) -> list[str]:
    from docx import Document

    document = Document(str(path))
    sequence = []
    for paragraph in document.paragraphs:
        if paragraph._p.xpath(".//w:drawing"):
            sequence.append("<IMG>")
        elif paragraph.text.strip():
            sequence.append(paragraph.text.strip())
    return sequence


def test_floating_figure_moves_with_caption_before_below_paragraph(tmp_path):
    source = tmp_path / "one-page-figure.pdf"
    target = tmp_path / "one-page-figure.docx"
    _make_pdf(source, "one_page")
    _convert_without_page_guard(source, target)

    sequence = _paragraph_sequence(target)
    image_index = sequence.index("<IMG>")
    caption_index = sequence.index("Figure 1. Sample floating figure caption.")
    below_index = sequence.index("Paragraph below the figure block.")
    assert "Left paragraph 3 overlaps or sits beside the figure." in sequence[:image_index]
    assert caption_index == image_index + 1
    assert below_index == caption_index + 1


def test_floating_figure_on_second_page_gets_caption_ownership(tmp_path):
    source = tmp_path / "second-page-figure.pdf"
    target = tmp_path / "second-page-figure.docx"
    _make_pdf(source, "second_page")
    _convert_without_page_guard(source, target)

    sequence = _paragraph_sequence(target)
    image_index = sequence.index("<IMG>")
    caption_index = sequence.index("Figure 1. Sample floating figure caption.")
    below_index = sequence.index("Paragraph below the figure block.")
    assert "Left paragraph 3 overlaps or sits beside the figure." in sequence[:image_index]
    assert caption_index == image_index + 1
    assert below_index == caption_index + 1


def test_two_pages_two_figures_each_keeps_own_caption(tmp_path):
    source = tmp_path / "two-figures.pdf"
    target = tmp_path / "two-figures.docx"
    _make_pdf(source, "two_figures")
    _convert_without_page_guard(source, target)

    sequence = _paragraph_sequence(target)
    assert sequence.count("<IMG>") == 2
    for number in (1, 2):
        image_index = sequence.index("<IMG>")
        caption = f"Figure {number}. Sample caption {number}."
        below = f"Page {number} below paragraph."
        caption_index = sequence.index(caption)
        below_index = sequence.index(below)
        assert caption_index == image_index + 1
        assert below_index == caption_index + 1
        # 第二张图在第一次找到之后，继续向后检查。
        sequence = sequence[image_index + 1 :]
