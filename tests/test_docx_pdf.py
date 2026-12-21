"""Word → PDF 的内置兜底渲染：没有 LibreOffice 时也要能转、不丢字。"""

from __future__ import annotations

import pymupdf
import pytest

from convert_tool.domain.exceptions import TaskCancelledError
from convert_tool.domain.value_objects import ConversionKey, FileFormat, Quality
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.docx_pdf import DocxToPdfConverter, _wrap

LONG_SENTENCE = (
    "这是正文段落，用来验证中文自动换行与段落间距是否正常。"
    "English words should wrap at spaces instead of splitting characters."
)


class _NoOffice:
    available = False


class _WithOffice:
    available = True

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []

    def convert_to(self, source, target_path, target) -> None:
        self.calls.append((str(source), str(target_path), str(target)))
        document = pymupdf.open()
        document.new_page().insert_text((72, 72), "by libreoffice")
        document.save(str(target_path))
        document.close()


def _make_docx(path, paragraphs: int = 3):
    import docx

    document = docx.Document()
    document.add_heading("教师职称评审表", level=1)
    for index in range(paragraphs):
        document.add_paragraph(f"{LONG_SENTENCE} #{index}")
    table = document.add_table(rows=2, cols=3)
    table.cell(0, 0).text = "项目"
    table.cell(0, 1).text = "数量"
    table.cell(0, 2).text = "备注"
    table.cell(1, 0).text = "论文"
    table.cell(1, 1).text = "3"
    table.cell(1, 2).text = "第一作者两篇"
    document.add_paragraph("表格后的段落。")
    document.save(str(path))
    return path


def _context(source, target, should_abort=None) -> ConversionContext:
    return ConversionContext(
        key=ConversionKey(FileFormat("docx"), FileFormat("pdf")),
        source_path=source,
        target_path=target,
        should_abort=should_abort,
    )


def _text_of(path) -> str:
    document = pymupdf.open(path)
    try:
        return "".join(page.get_text() for page in document)
    finally:
        document.close()


def test_render_without_libreoffice_keeps_full_text(tmp_path):
    source = _make_docx(tmp_path / "in.docx")
    target = tmp_path / "out.pdf"

    DocxToPdfConverter(_NoOffice()).convert(_context(source, target))

    assert target.is_file()
    text = _text_of(target).replace("\n", "")
    assert "教师职称评审表" in text
    # 长句必须完整落在 PDF 里（旧实现用 insert_text 会在页宽处截断）
    assert "should wrap at spaces" in text
    assert "instead of splitting characters." in text
    assert "第一作者两篇" in text
    assert "表格后的段落。" in text


def test_render_paginates_long_documents(tmp_path):
    source = _make_docx(tmp_path / "in.docx", paragraphs=120)
    target = tmp_path / "out.pdf"

    DocxToPdfConverter(_NoOffice()).convert(_context(source, target))

    document = pymupdf.open(target)
    try:
        assert document.page_count > 1
        last = document[-1].get_text()
    finally:
        document.close()
    assert "#119" in last.replace("\n", "")


def test_delegates_to_libreoffice_when_available(tmp_path):
    source = _make_docx(tmp_path / "in.docx")
    target = tmp_path / "out.pdf"
    runner = _WithOffice()

    DocxToPdfConverter(runner).convert(_context(source, target))

    assert runner.calls == [(str(source), str(target), "pdf")]
    assert "by libreoffice" in _text_of(target)


def test_cancellation_is_honoured(tmp_path):
    source = _make_docx(tmp_path / "in.docx")

    with pytest.raises(TaskCancelledError):
        DocxToPdfConverter(_NoOffice()).convert(
            _context(source, tmp_path / "out.pdf", should_abort=lambda: True)
        )


def test_wrap_does_not_split_ascii_words():
    font = pymupdf.Font("china-ss")

    lines = _wrap(LONG_SENTENCE, font, 11.0, 480)

    assert len(lines) > 1
    assert "should wrap at spaces" in " ".join(lines)
    # 每一行末尾都应是完整单词，而不是被硬切出的半个词
    for line in lines[:-1]:
        assert line.split()[-1] in LONG_SENTENCE.split()


def test_docx_to_pdf_capability_available_without_libreoffice():
    from convert_tool.infrastructure.converters.factory import build_converter_registry

    registry = build_converter_registry()
    key = ConversionKey(FileFormat("docx"), FileFormat("pdf"))
    capability = next(item for item in registry.capabilities() if item.key == key)

    assert capability.available is True
    assert capability.quality is Quality.BEST_EFFORT
    assert "LibreOffice" in capability.label


def test_render_preserves_inline_images(tmp_path):
    pytest.importorskip("PIL")
    import docx
    from PIL import Image

    image_path = tmp_path / "pic.png"
    Image.new("RGB", (120, 60), (0, 180, 0)).save(image_path)
    document = docx.Document()
    document.add_paragraph("图片前的正文。")
    document.add_picture(str(image_path))
    document.add_paragraph("图片后的正文。")
    source = tmp_path / "image.docx"
    expected_width_pt = document.inline_shapes[0].width.pt
    document.save(str(source))
    target = tmp_path / "image.pdf"

    DocxToPdfConverter(_NoOffice()).convert(_context(source, target))

    pdf = pymupdf.open(target)
    try:
        page = pdf[0]
        assert len(page.get_images(full=True)) == 1
        infos = page.get_image_info()
        assert infos and infos[0]["bbox"][2] - infos[0]["bbox"][0] == pytest.approx(
            expected_width_pt, abs=1.0
        )
        text = page.get_text().replace("\n", "")
        assert "图片前的正文。" in text and "图片后的正文。" in text
    finally:
        pdf.close()


def test_render_adds_list_bullets_and_numbers(tmp_path):
    import docx

    document = docx.Document()
    document.add_paragraph("第一项", style="List Bullet")
    document.add_paragraph("第二项", style="List Bullet")
    document.add_paragraph("步骤一", style="List Number")
    document.add_paragraph("步骤二", style="List Number")
    source = tmp_path / "list.docx"
    document.save(str(source))
    target = tmp_path / "list.pdf"

    DocxToPdfConverter(_NoOffice()).convert(_context(source, target))

    text = _text_of(target)
    assert "• 第一项" in text and "• 第二项" in text
    assert "1. 步骤一" in text and "2. 步骤二" in text


def test_render_includes_nested_table_text(tmp_path):
    import docx

    document = docx.Document()
    outer = document.add_table(rows=1, cols=1)
    nested = outer.cell(0, 0).add_table(rows=1, cols=1)
    nested.cell(0, 0).text = "嵌套表格内容"
    source = tmp_path / "nested.docx"
    document.save(str(source))
    target = tmp_path / "nested.pdf"

    DocxToPdfConverter(_NoOffice()).convert(_context(source, target))

    assert "嵌套表格内容" in _text_of(target)


def test_textbox_lines_deduplicates_alternate_content_fallback():
    from docx.oxml import parse_xml

    from convert_tool.infrastructure.converters.docx_pdf import _textbox_lines

    xml = (
        '<w:p xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006">'
        "<w:r><mc:AlternateContent><mc:Choice><w:txbxContent>"
        "<w:p><w:r><w:t>文本框内容</w:t></w:r></w:p>"
        "</w:txbxContent></mc:Choice><mc:Fallback><w:txbxContent>"
        "<w:p><w:r><w:t>文本框内容</w:t></w:r></w:p>"
        "</w:txbxContent></mc:Fallback></mc:AlternateContent></w:r></w:p>"
    )
    assert _textbox_lines(parse_xml(xml)) == ["文本框内容"]


def test_render_honors_explicit_page_breaks(tmp_path):
    import docx
    from docx.enum.text import WD_BREAK

    document = docx.Document()
    document.add_paragraph("第一页内容")
    document.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    document.add_paragraph("第二页内容")
    source = tmp_path / "pages.docx"
    document.save(str(source))
    target = tmp_path / "pages.pdf"

    DocxToPdfConverter(_NoOffice()).convert(_context(source, target))

    pdf = pymupdf.open(target)
    try:
        assert pdf.page_count >= 2
        first = "".join(page.get_text() for page in pdf[:1])
        rest = "".join(page.get_text() for page in pdf[1:])
        assert "第一页内容" in first and "第二页内容" not in first
        assert "第二页内容" in rest
    finally:
        pdf.close()
