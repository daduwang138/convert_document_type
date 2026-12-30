"""PDF → HTML（语义 / 保真）与 Excel → HTML 的结构保真约束。"""

from __future__ import annotations

import pytest

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.pdf_html import PdfToHtmlConverter
from convert_tool.infrastructure.converters.spreadsheet_html import SpreadsheetToHtmlConverter


def _context(source, target, source_format: str, target_format: str) -> ConversionContext:
    return ConversionContext(
        ConversionKey(FileFormat(source_format), FileFormat(target_format)), source, target
    )


def _two_column_pdf(path):
    import pymupdf

    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((200, 60), "REPORT TITLE", fontsize=20, fontname="china-s")
    left = [
        "第一段第一行内容",
        "第一段第二行接续",
        "第二段另起一行",
    ]
    right = [
        "右栏第一行内容",
        "右栏第二行接续",
        "右栏第三行内容",
    ]
    for index, text in enumerate(left):
        page.insert_text((60, 120 + index * 16), text, fontsize=10, fontname="china-s")
    for index, text in enumerate(right):
        page.insert_text((320, 120 + index * 16), text, fontsize=10, fontname="china-s")
    page.insert_text((290, 800), "7", fontsize=9)
    document.save(path)
    document.close()


def test_semantic_mode_builds_paragraphs_not_character_soup(tmp_path):
    pdf = tmp_path / "two_col.pdf"
    _two_column_pdf(pdf)
    out = tmp_path / "out.html"

    PdfToHtmlConverter("semantic").convert(_context(pdf, out, "pdf", "html"))
    html = out.read_text(encoding="utf-8")

    assert "<h1>REPORT TITLE</h1>" in html
    paragraphs = [line for line in html.splitlines() if line.startswith("<p>")]
    # 行被并成段落：不应出现「单字符段落」这种碎片
    assert all(len(_text(item)) > 4 for item in paragraphs)
    assert any("第一段第一行内容" in item and "第一段第二行接续" in item for item in paragraphs)
    # 两栏不串行：左栏段落里不该出现右栏文字
    assert not any("第一段" in item and "右栏" in item for item in paragraphs)


def test_semantic_mode_drops_page_number(tmp_path):
    pdf = tmp_path / "two_col.pdf"
    _two_column_pdf(pdf)
    out = tmp_path / "out.html"

    PdfToHtmlConverter("semantic").convert(_context(pdf, out, "pdf", "html"))

    assert "<p>7</p>" not in out.read_text(encoding="utf-8")


def test_fixed_mode_positions_spans_absolutely(tmp_path):
    pdf = tmp_path / "two_col.pdf"
    _two_column_pdf(pdf)
    out = tmp_path / "out.html"

    PdfToHtmlConverter("fixed").convert(_context(pdf, out, "pdf", "html"))
    html = out.read_text(encoding="utf-8")

    assert "@page{size:595.00pt 842.00pt;margin:0}" in html
    assert 'style="left:60.00pt;top:' in html
    assert "font-size:10.00pt" in html
    assert 'class="page"' in html


def test_missing_text_layer_raises_clear_error(tmp_path):
    import pymupdf

    pdf = tmp_path / "blank.pdf"
    document = pymupdf.open()
    document.new_page()
    document.save(pdf)
    document.close()

    with pytest.raises(ConversionError) as error:
        PdfToHtmlConverter("semantic").convert(_context(pdf, tmp_path / "o.html", "pdf", "html"))
    assert "没有文本层" in str(error.value)


def _text(fragment: str) -> str:
    return fragment.split("<p>", 1)[-1].rstrip("</p>")


class _FakePage:
    """最小页面桩：只提供 page_semantic_blocks 需要的接口。"""

    def __init__(self, lines: list[tuple[str, tuple[float, float, float, float]]]) -> None:
        from types import SimpleNamespace

        self.rect = SimpleNamespace(height=842.0)
        self._dict = {
            "blocks": [
                {
                    "type": 0,
                    "bbox": bbox,
                    "lines": [
                        {
                            "bbox": bbox,
                            "spans": [{"text": text, "size": 10.0, "bbox": bbox}],
                        }
                    ],
                }
                for text, bbox in lines
            ]
        }
        self._tables = SimpleNamespace(tables=[])

    def find_tables(self):
        return self._tables

    def get_text(self, kind: str):
        assert kind == "dict"
        return self._dict


def test_semantic_blocks_join_wrapped_list_item():
    from convert_tool.infrastructure.converters.pdf_html import page_semantic_blocks

    page = _FakePage(
        [
            ("• 第一项内容", (60.0, 100.0, 200.0, 112.0)),
            ("继续的换行文本", (60.0, 114.0, 200.0, 126.0)),
            ("• 第二项", (60.0, 140.0, 200.0, 152.0)),
        ]
    )

    blocks = page_semantic_blocks(page, body=10.0)

    lists = [block for block in blocks if block["kind"] == "list"]
    assert len(lists) == 1
    assert lists[0]["items"] == ["第一项内容继续的换行文本", "第二项"]
    assert [block for block in blocks if block["kind"] == "paragraph"] == []


def test_spreadsheet_html_keeps_merges_and_sheets(tmp_path):
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = "成绩"
    sheet["A1"] = "姓名"
    sheet["B1"] = "成绩"
    sheet["A2"] = "张三"
    sheet["B2"] = 91
    sheet["A3"] = "李四"
    sheet["B3"] = 85
    sheet.merge_cells("A4:B4")
    sheet["A4"] = "合计 & <备注>"
    sheet.column_dimensions["A"].width = 20
    other = book.create_sheet("说明")
    other["A1"] = "第二张表"
    source = tmp_path / "book.xlsx"
    book.save(source)

    out = tmp_path / "book.html"
    SpreadsheetToHtmlConverter().convert(_context(source, out, "xlsx", "html"))
    html = out.read_text(encoding="utf-8")

    assert '<nav class="sheets">' in html  # 多 sheet 带导航
    assert 'id="sheet-说明"' in html
    assert 'colspan="2"' in html
    assert "合计 &amp; &lt;备注&gt;" in html  # 转义，不注入标签
    assert "<td" in html and "张三" in html


def _image_pdf(path, tmp_path, *, rgba: bool = False):
    import pymupdf
    from PIL import Image

    image_path = tmp_path / ("alpha.png" if rgba else "pic.png")
    color = (0, 180, 0, 128) if rgba else (0, 180, 0)
    Image.new("RGBA" if rgba else "RGB", (40, 30), color).save(image_path)
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((60, 80), "图片页标题", fontsize=18, fontname="china-s")
    page.insert_text((60, 120), "正文说明文字", fontsize=10, fontname="china-s")
    page.insert_image(pymupdf.Rect(60, 150, 180, 240), filename=str(image_path))
    document.save(path)
    document.close()
    return path


def test_semantic_and_fixed_html_include_embedded_images(tmp_path):
    pdf = _image_pdf(tmp_path / "img.pdf", tmp_path)
    semantic = tmp_path / "semantic.html"
    fixed = tmp_path / "fixed.html"

    PdfToHtmlConverter("semantic").convert(_context(pdf, semantic, "pdf", "html"))
    PdfToHtmlConverter("fixed").convert(_context(pdf, fixed, "pdf", "html"))

    semantic_html = semantic.read_text(encoding="utf-8")
    assert '<figure class="pdf-figure"><img src="data:image/png;base64,' in semantic_html
    assert "图片页标题" in semantic_html and "正文说明文字" in semantic_html
    fixed_html = fixed.read_text(encoding="utf-8")
    assert 'class="pdf-image-fixed" src="data:image/png;base64,' in fixed_html
    assert "left:60.00pt;top:150.00pt;width:120.00pt;height:90.00pt" in fixed_html


def test_pdf_to_xml_includes_image_element_without_affecting_text_blocks(tmp_path):
    import base64
    import io
    import xml.etree.ElementTree as ET

    from PIL import Image

    from convert_tool.infrastructure.converters.pdf_xml import PdfToXmlConverter

    pdf = _image_pdf(tmp_path / "img.pdf", tmp_path)
    out = tmp_path / "out.xml"
    PdfToXmlConverter().convert(_context(pdf, out, "pdf", "xml"))

    root = ET.fromstring(out.read_text(encoding="utf-8"))
    images = root.findall(".//image")
    assert len(images) == 1
    assert images[0].get("x") == "60.00" and images[0].get("w") == "120.00"
    assert images[0].get("width") == "40" and images[0].get("height") == "30"
    prefix = "data:image/png;base64,"
    assert images[0].get("src", "").startswith(prefix)
    decoded = base64.b64decode(images[0].get("src", "")[len(prefix) :])
    assert Image.open(io.BytesIO(decoded)).size == (40, 30)


def test_page_image_elements_composites_smask_into_rgba_png(tmp_path):
    import base64
    import io

    import pymupdf
    from PIL import Image

    from convert_tool.infrastructure.converters.pdf_images import page_image_elements

    pdf = _image_pdf(tmp_path / "alpha.pdf", tmp_path, rgba=True)
    document = pymupdf.open(pdf)
    try:
        elements = page_image_elements(document[0])
    finally:
        document.close()
    assert len(elements) == 1
    uri = elements[0]["image"]["src"]
    assert uri.startswith("data:image/png;base64,")
    decoded = base64.b64decode(uri.split(",", 1)[1])
    image = Image.open(io.BytesIO(decoded))
    assert image.mode == "RGBA"
    assert image.size == (40, 30)
    assert image.getpixel((10, 10))[3] == 128
