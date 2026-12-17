"""块级编辑（`pdf_edit_content`）：改字 / 删字 / 换图 / 贴图 / 批注。

五个动作各有一条真实 PDF 断点：产物读回来核对文本层、图片对象与注释，
而不是只看「函数没抛异常」。定位、字号继承这类容易退化的细节单独锁住。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

pymupdf = pytest.importorskip("pymupdf")

from convert_tool.domain.exceptions import InvalidOperationInputError  # noqa: E402
from convert_tool.infrastructure.operations.edit_content import edit_pdf_content  # noqa: E402


def _source(tmp_path: Path) -> Path:
    path = tmp_path / "source.pdf"
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 100), "甲方：张三", fontsize=12, fontname="china-s")
    page.insert_text(
        (72, 140), "金额 3500 元", fontsize=11, fontname="china-s", color=(0.85, 0.1, 0.1)
    )
    page.insert_text((72, 400), "备注：无", fontsize=10, fontname="china-s")
    document.save(str(path))
    document.close()
    return path


def _image(tmp_path: Path) -> Path:
    path = tmp_path / "stamp.png"
    pixmap = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 120, 80), False)
    pixmap.set_rect(pixmap.irect, (200, 30, 30))
    pixmap.save(str(path))
    return path


def _text(path: Path) -> str:
    document = pymupdf.open(str(path))
    try:
        return "\n".join(page.get_text("text") for page in document)
    finally:
        document.close()


def test_update_text_replaces_and_keeps_style(tmp_path):
    source = _source(tmp_path)
    target = tmp_path / "out.pdf"
    edit_pdf_content(
        [source],
        target,
        {"action": "update_text", "replacements": '[{"old": "张三", "new": "李四"}]'},
    )
    text = _text(target)
    assert "李四" in text
    assert "张三" not in text
    document = pymupdf.open(str(target))
    try:
        spans = [
            span
            for block in document[0].get_text("dict")["blocks"]
            for line in block.get("lines", [])
            for span in line.get("spans", [])
            if "李四" in span["text"]
        ]
    finally:
        document.close()
    assert spans, "替换后的文本必须在文本层里"
    assert abs(spans[0]["size"] - 12) < 0.6, "应继承原字号"
    # 位置不变：仍在原来那一行的基线上
    assert abs(spans[0]["origin"][1] - 100) < 2.5


def test_update_text_shrinks_long_replacement_to_fit(tmp_path):
    """长文本按 fit=shrink 缩字号塞进原框，不向右压邻格。"""
    source = _source(tmp_path)
    target = tmp_path / "long.pdf"
    edit_pdf_content(
        [source],
        target,
        {
            "action": "update_text",
            "replacements": '[{"old": "金额 3500 元", "new": "金额 3500 元（含税，最终以发票为准）"}]',
            "fit": "shrink",
        },
    )
    document = pymupdf.open(str(target))
    try:
        page = document[0]
        spans = [
            span
            for block in page.get_text("dict")["blocks"]
            for line in block.get("lines", [])
            for span in line.get("spans", [])
            if "含税" in span["text"]
        ]
        assert spans, "新文本必须在文本层里"
        assert spans[0]["size"] < 11, "长文本应缩字号"
        assert spans[0]["bbox"][2] <= 72 + 200, "不应长到页面外或压住右侧内容"
    finally:
        document.close()


def test_delete_text_removes_characters(tmp_path):
    source = _source(tmp_path)
    target = tmp_path / "deleted.pdf"
    edit_pdf_content(
        [source],
        target,
        {"action": "delete_text", "replacements": '[{"old": "备注：无"}]'},
    )
    text = _text(target)
    assert "备注：无" not in text
    assert "甲方" in text, "其他内容不受影响"


def test_insert_image_places_object(tmp_path):
    source = _source(tmp_path)
    image = _image(tmp_path)
    target = tmp_path / "stamped.pdf"
    edit_pdf_content(
        [source, image],
        target,
        {"action": "insert_image", "x": "300", "y": "600", "width": "120", "anchor": "top-left"},
    )
    document = pymupdf.open(str(target))
    try:
        assert document[0].get_images(full=True), "贴图后页面应出现图片对象"
        info = document[0].get_image_info()
    finally:
        document.close()
    assert info and info[0]["bbox"][0] >= 299, "贴图应落在指定位置"


def test_replace_image_covers_region(tmp_path):
    source = _source(tmp_path)
    image = _image(tmp_path)
    target = tmp_path / "replaced.pdf"
    edit_pdf_content(
        [source, image],
        target,
        {"action": "replace_image", "page": "1", "rect": "60,60,240,200"},
    )
    document = pymupdf.open(str(target))
    try:
        assert document[0].get_images(full=True)
    finally:
        document.close()


def test_replace_image_requires_rect(tmp_path):
    source = _source(tmp_path)
    image = _image(tmp_path)
    with pytest.raises(InvalidOperationInputError):
        edit_pdf_content(
            [source, image], tmp_path / "bad.pdf", {"action": "replace_image", "page": "1"}
        )


def test_annotate_by_text_and_by_style(tmp_path):
    source = _source(tmp_path)
    target = tmp_path / "annotated.pdf"
    edit_pdf_content(
        [source],
        target,
        {"action": "annotate", "text": "甲方", "style": "highlight", "content": "重点"},
    )
    document = pymupdf.open(str(target))
    try:
        page = document[0]
        annots = list(page.annots() or [])
        assert annots, "应写入注释"
        kinds = {annot.type[1] for annot in annots}
    finally:
        document.close()
    assert "Highlight" in kinds


def test_annotate_freetext_carries_content(tmp_path):
    source = _source(tmp_path)
    target = tmp_path / "note.pdf"
    edit_pdf_content(
        [source],
        target,
        {
            "action": "annotate",
            "rect": "60,380,300,420",
            "style": "freetext",
            "content": "此处需复核",
        },
    )
    document = pymupdf.open(str(target))
    try:
        page = document[0]
        annots = list(page.annots() or [])
        assert annots
        assert "此处需复核" in (annots[0].info.get("content") or "")
    finally:
        document.close()


def test_annotate_without_target_reports_error(tmp_path):
    source = _source(tmp_path)
    with pytest.raises(InvalidOperationInputError):
        edit_pdf_content([source], tmp_path / "bad.pdf", {"action": "annotate"})


def test_unknown_action_rejected(tmp_path):
    source = _source(tmp_path)
    with pytest.raises(InvalidOperationInputError):
        edit_pdf_content([source], tmp_path / "bad.pdf", {"action": "shred"})


def test_update_text_finds_spaced_glyphs(tmp_path):
    """中文 PDF 常见「张 三」这种带定位空格的文本层，search_for 会直接失配。"""
    path = tmp_path / "spaced.pdf"
    document = pymupdf.open()
    page = document.new_page(width=400, height=300)
    page.insert_text((60, 100), "客 户 张 三", fontsize=12, fontname="china-s")
    document.save(str(path))
    document.close()

    target = tmp_path / "spaced_out.pdf"
    edit_pdf_content(
        [path],
        target,
        {"action": "update_text", "replacements": '[{"old": "张三", "new": "李四"}]'},
    )
    text = _text(target)
    assert "李四" in text
    assert "张三" not in text
    # 前面的「客户」不受影响：擦除范围只是字形紧框
    assert "客" in text and "户" in text


def test_update_text_keeps_table_borders(tmp_path):
    """改一个单元格不能把表框线一起擦掉。"""
    path = tmp_path / "table.pdf"
    document = pymupdf.open()
    page = document.new_page(width=400, height=300)
    page.draw_rect(pymupdf.Rect(50, 80, 350, 180), color=(0, 0, 0), width=1.2)
    page.draw_line(pymupdf.Point(50, 130), pymupdf.Point(350, 130), color=(0, 0, 0), width=1.2)
    page.insert_text((60, 115), "合计 3500", fontsize=12, fontname="china-s")
    document.save(str(path))
    document.close()
    before = pymupdf.open(str(path))[0].get_drawings()
    pymupdf.open(str(path)).close()

    target = tmp_path / "table_out.pdf"
    edit_pdf_content(
        [path],
        target,
        {"action": "update_text", "replacements": '[{"old": "合计 3500", "new": "合计 4200"}]'},
    )
    document = pymupdf.open(str(target))
    try:
        page = document[0]
        after = page.get_drawings()
        text = page.get_text("text")
    finally:
        document.close()
    assert "4200" in text
    assert len(after) >= len(before), "框线不能被擦除"


def test_not_found_message_names_the_text(tmp_path):
    source = _source(tmp_path)
    with pytest.raises(InvalidOperationInputError) as error:
        edit_pdf_content(
            [source],
            tmp_path / "miss.pdf",
            {"action": "update_text", "replacements": '[{"old": "不存在的字样", "new": "X"}]'},
        )
    assert "不存在的字样" in str(error.value)
    assert "已检索" in str(error.value)


def test_shape_annotations_rect_circle_line(tmp_path):
    source = _source(tmp_path)
    for style in ("rect", "circle", "line"):
        target = tmp_path / f"{style}.pdf"
        edit_pdf_content(
            [source],
            target,
            {"action": "annotate", "style": style, "rect": "72,80,220,120"},
        )
        document = pymupdf.open(str(target))
        try:
            page = document[0]
            annots = list(page.annots() or [])
            assert len(annots) == 1
            expected = {"rect": "square", "circle": "circle", "line": "line"}[style]
            assert annots[0].type[1].lower() == expected
        finally:
            document.close()


def test_flatten_annotations_removes_objects_and_keeps_appearance(tmp_path):
    source = _source(tmp_path)
    annotated = tmp_path / "annotated.pdf"
    edit_pdf_content(
        [source],
        annotated,
        {
            "action": "annotate",
            "style": "freetext",
            "rect": "72,200,260,240",
            "content": "已阅",
        },
    )
    target = tmp_path / "flat.pdf"
    edit_pdf_content([annotated], target, {"action": "flatten_annotations"})
    document = pymupdf.open(str(target))
    try:
        assert not document.has_annots()
        rendered = document[0].get_pixmap(dpi=72)
        assert rendered.samples
    finally:
        document.close()


def test_flatten_annotations_rejects_document_without_annotations(tmp_path):
    source = _source(tmp_path)
    with pytest.raises(InvalidOperationInputError, match="没有可扁平化"):
        edit_pdf_content([source], tmp_path / "o.pdf", {"action": "flatten_annotations"})


def test_signature_defaults_to_last_page_bottom_center(tmp_path):
    source = tmp_path / "two_pages.pdf"
    document = pymupdf.open()
    for _ in range(2):
        page = document.new_page(width=595, height=842)
        page.insert_text((72, 100), "内容", fontsize=12, fontname="china-s")
    document.save(str(source))
    document.close()
    image = _image(tmp_path)
    target = tmp_path / "signed.pdf"
    edit_pdf_content(
        [source, image],
        target,
        {"action": "signature", "x": "300", "y": "800", "width": "100"},
    )
    document = pymupdf.open(str(target))
    try:
        assert not document[0].get_images(full=True)
        images = document[1].get_images(full=True)
        assert images
        rect = document[1].get_image_rects(images[0][0])[0]
        assert rect.x0 == pytest.approx(250.0)
        assert rect.x1 == pytest.approx(350.0)
        assert rect.y1 == pytest.approx(800.0)
    finally:
        document.close()


def test_add_and_update_form_text_field(tmp_path):
    source = _source(tmp_path)
    created = tmp_path / "form.pdf"
    edit_pdf_content(
        [source],
        created,
        {
            "action": "add_form_field",
            "field_name": "applicant",
            "field_value": "张三",
            "rect": "72,500,260,524",
        },
    )
    document = pymupdf.open(str(created))
    try:
        widgets = list(document[0].widgets() or [])
        assert len(widgets) == 1
        assert widgets[0].field_name == "applicant"
        assert widgets[0].field_value == "张三"
    finally:
        document.close()
    updated = tmp_path / "form_updated.pdf"
    edit_pdf_content(
        [created],
        updated,
        {
            "action": "update_form_field",
            "field_name": "applicant",
            "field_value": "李四",
            "rect": "72,510,300,538",
        },
    )
    document = pymupdf.open(str(updated))
    try:
        widget = next(iter(document[0].widgets() or []))
        assert widget.field_value == "李四"
        assert widget.rect.width == pytest.approx(228.0)
    finally:
        document.close()


def test_add_form_checkbox_and_reject_duplicate_or_unknown(tmp_path):
    source = _source(tmp_path)
    target = tmp_path / "checkbox.pdf"
    edit_pdf_content(
        [source],
        target,
        {
            "action": "add_form_field",
            "field_name": "agree",
            "field_type": "checkbox",
            "field_value": "true",
            "rect": "72,530,88,546",
        },
    )
    document = pymupdf.open(str(target))
    try:
        widget = next(iter(document[0].widgets() or []))
        assert widget.field_name == "agree"
        assert widget.field_type == pymupdf.PDF_WIDGET_TYPE_CHECKBOX
        assert widget.field_value in (True, "Yes", "On")
    finally:
        document.close()
    with pytest.raises(InvalidOperationInputError, match="已存在"):
        edit_pdf_content(
            [target],
            tmp_path / "dup.pdf",
            {
                "action": "add_form_field",
                "field_name": "agree",
                "rect": "72,560,88,576",
            },
        )
    with pytest.raises(InvalidOperationInputError, match="未找到"):
        edit_pdf_content(
            [source],
            tmp_path / "missing.pdf",
            {"action": "update_form_field", "field_name": "nope", "field_value": "x"},
        )
    with pytest.raises(InvalidOperationInputError, match="field_type"):
        edit_pdf_content(
            [source],
            tmp_path / "bad.pdf",
            {
                "action": "add_form_field",
                "field_name": "x",
                "field_type": "radio",
                "rect": "72,560,88,576",
            },
        )
