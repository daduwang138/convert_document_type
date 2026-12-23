"""PDF 页面级操作：页码、旋转、裁剪、水印。"""

from __future__ import annotations

import pytest

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.domain.value_objects import OperationType
from convert_tool.infrastructure.operations.factory import build_operation_registry
from convert_tool.infrastructure.operations.pages import (
    add_page_numbers,
    add_watermark,
    crop_pdf,
    edit_pages,
    rotate_pdf,
)
from convert_tool.infrastructure.operations.params import CleanupParams, PageEditParams
from convert_tool.infrastructure.operations.security import remove_watermark


def _make_pdf(path, pages: int = 2):
    import pymupdf

    document = pymupdf.open()
    for _ in range(pages):
        page = document.new_page()
        page.insert_text((72, 72), "content")
    document.save(path)
    document.close()


def _page_count(path) -> int:
    import pymupdf

    document = pymupdf.open(path)
    try:
        return document.page_count
    finally:
        document.close()


def _extract(path) -> str:
    import pymupdf

    document = pymupdf.open(path)
    try:
        return "".join(page.get_text() for page in document)
    finally:
        document.close()


def test_add_page_numbers_writes_numbers(tmp_path):
    pdf = tmp_path / "in.pdf"
    _make_pdf(pdf)
    out = tmp_path / "out.pdf"

    add_page_numbers([pdf], out, {"position": "bottom", "start": "5"})

    text = _extract(out)
    assert "5" in text and "6" in text
    assert _page_count(out) == 2


def test_add_page_numbers_rejects_bad_position(tmp_path):
    pdf = tmp_path / "in.pdf"
    _make_pdf(pdf)
    with pytest.raises(InvalidOperationInputError, match="position"):
        add_page_numbers([pdf], tmp_path / "out.pdf", {"position": "middle"})


def test_rotate_pdf_changes_rotation(tmp_path):
    import pymupdf

    pdf = tmp_path / "in.pdf"
    _make_pdf(pdf)
    out = tmp_path / "out.pdf"

    rotate_pdf([pdf], out, {"angle": "90"})

    document = pymupdf.open(out)
    try:
        assert all(page.rotation == 90 for page in document)
    finally:
        document.close()


def test_rotate_pdf_rejects_non_right_angle(tmp_path):
    pdf = tmp_path / "in.pdf"
    _make_pdf(pdf)
    with pytest.raises(InvalidOperationInputError, match="90"):
        rotate_pdf([pdf], tmp_path / "out.pdf", {"angle": "45"})


def test_crop_pdf_changes_page_rect(tmp_path):
    import pymupdf

    pdf = tmp_path / "in.pdf"
    _make_pdf(pdf)
    out = tmp_path / "out.pdf"
    original = pymupdf.open(pdf)[0].rect

    crop_pdf([pdf], out, {"left": "10", "top": "20", "right": "10", "bottom": "20"})

    document = pymupdf.open(out)
    try:
        cropped = document[0].rect
        assert cropped.width < original.width
        assert cropped.height < original.height
    finally:
        document.close()


def test_add_watermark_embeds_text(tmp_path):
    pdf = tmp_path / "in.pdf"
    _make_pdf(pdf)
    out = tmp_path / "out.pdf"

    add_watermark([pdf], out, {"text": "CONFIDENTIAL", "opacity": "20"})

    assert "CONFIDENTIAL" in _extract(out)


def test_parse_page_selection_supports_ranges():
    from convert_tool.infrastructure.operations.params import _parse_page_selection

    assert _parse_page_selection("1-3,5", 5) == [0, 1, 2, 4]
    assert _parse_page_selection("2-", 5) == [1, 2, 3, 4]
    assert _parse_page_selection("-2", 5) == [0, 1]
    assert _parse_page_selection("3,3,1", 5) == [2, 0]  # 去重保序


def test_parse_page_selection_rejects_out_of_range():
    from convert_tool.infrastructure.operations.params import _parse_page_selection

    with pytest.raises(InvalidOperationInputError, match="超出范围"):
        _parse_page_selection("9", 5)
    with pytest.raises(InvalidOperationInputError, match="pages"):
        _parse_page_selection("", 5)


def _page_texts(path) -> list[str]:
    import pymupdf

    document = pymupdf.open(path)
    try:
        return [page.get_text().strip() for page in document]
    finally:
        document.close()


def _make_numbered_pdf(path, pages: int = 5):
    import pymupdf

    document = pymupdf.open()
    for index in range(pages):
        document.new_page().insert_text((72, 72), f"P{index + 1}")
    document.save(path)
    document.close()


def test_edit_pages_delete_keeps_others(tmp_path):
    pdf = tmp_path / "in.pdf"
    _make_numbered_pdf(pdf)
    out = tmp_path / "out.pdf"

    edit_pages([pdf], out, PageEditParams.from_mapping({"action": "delete", "pages": "2,4"}))

    assert _page_texts(out) == ["P1", "P3", "P5"]


def test_edit_pages_delete_all_is_rejected(tmp_path):
    pdf = tmp_path / "in.pdf"
    _make_numbered_pdf(pdf, 2)
    with pytest.raises(InvalidOperationInputError, match="不能删除全部页面"):
        edit_pages(
            [pdf],
            tmp_path / "out.pdf",
            PageEditParams.from_mapping({"action": "delete", "pages": "1-2"}),
        )


def test_edit_pages_extract_keeps_selected(tmp_path):
    pdf = tmp_path / "in.pdf"
    _make_numbered_pdf(pdf)
    out = tmp_path / "out.pdf"

    edit_pages([pdf], out, PageEditParams.from_mapping({"action": "extract", "pages": "3,5"}))

    assert _page_texts(out) == ["P3", "P5"]


def test_edit_pages_reorder_follows_given_order(tmp_path):
    pdf = tmp_path / "in.pdf"
    _make_numbered_pdf(pdf, 3)
    out = tmp_path / "out.pdf"

    edit_pages([pdf], out, PageEditParams.from_mapping({"action": "reorder", "pages": "3,1,2"}))

    assert _page_texts(out) == ["P3", "P1", "P2"]


def test_edit_pages_reorder_requires_full_permutation(tmp_path):
    pdf = tmp_path / "in.pdf"
    _make_numbered_pdf(pdf, 3)
    with pytest.raises(InvalidOperationInputError, match="全部页面"):
        edit_pages(
            [pdf],
            tmp_path / "out.pdf",
            PageEditParams.from_mapping({"action": "reorder", "pages": "1,2"}),
        )


def test_edit_pages_rejects_unknown_action(tmp_path):
    pdf = tmp_path / "in.pdf"
    _make_numbered_pdf(pdf, 2)
    with pytest.raises(InvalidOperationInputError, match="action"):
        edit_pages(
            [pdf],
            tmp_path / "out.pdf",
            PageEditParams.from_mapping({"action": "shuffle", "pages": "1"}),
        )


def test_remove_text_watermark_keeps_body_text(tmp_path):
    """斜向文字水印可被 search_for 命中并底层删除，正文保留。"""
    import pymupdf

    pdf = tmp_path / "in.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "BODY CONTENT", fontsize=14)
    doc.save(pdf)
    doc.close()
    with_watermark = tmp_path / "wm.pdf"
    add_watermark([pdf], with_watermark, {"text": "内部资料", "opacity": "20"})

    out = tmp_path / "clean.pdf"
    remove_watermark([with_watermark], out, CleanupParams.from_mapping({"text": "内部资料"}))

    opened = pymupdf.open(out)
    try:
        text = opened[0].get_text()
        assert "内部资料" not in text
        assert "BODY CONTENT" in text
    finally:
        opened.close()


def test_remove_watermark_removes_multiple_needles(tmp_path):
    import pymupdf

    pdf = tmp_path / "in.pdf"
    _make_pdf(pdf, 1)
    marked = tmp_path / "marked.pdf"
    doc = pymupdf.open(pdf)
    page = doc[0]
    page.insert_text((72, 150), "WATERMARK_A", fontsize=20, fill_opacity=0.3)
    page.insert_text((72, 200), "WATERMARK_B", fontsize=20, fill_opacity=0.3)
    doc.save(marked)
    doc.close()

    out = tmp_path / "clean.pdf"
    remove_watermark(
        [marked], out, CleanupParams.from_mapping({"text": "WATERMARK_A, WATERMARK_B"})
    )

    text = pymupdf.open(out)[0].get_text()
    assert "WATERMARK_A" not in text and "WATERMARK_B" not in text
    assert "content" in text


def test_remove_watermark_reports_when_nothing_found(tmp_path):
    """既没给出水印文字、文本层也无水印特征时，明确报错而不是静默成功。"""
    pdf = tmp_path / "in.pdf"
    _make_pdf(pdf)
    with pytest.raises(InvalidOperationInputError, match="未检测到水印"):
        remove_watermark([pdf], tmp_path / "out.pdf", CleanupParams.from_mapping({}))


def test_remove_watermark_auto_detects_text_watermark(tmp_path):
    """不输入水印文字时，跨页重复的斜向水印应被自动识别并删除。"""
    import pymupdf

    pdf = tmp_path / "in.pdf"
    doc = pymupdf.open()
    for _ in range(3):
        doc.new_page().insert_text((72, 72), "BODY CONTENT", fontsize=14)
    doc.save(pdf)
    doc.close()
    with_watermark = tmp_path / "wm.pdf"
    add_watermark([pdf], with_watermark, {"text": "内部资料", "opacity": "20"})

    out = tmp_path / "clean.pdf"
    remove_watermark([with_watermark], out, CleanupParams.from_mapping({}))

    opened = pymupdf.open(out)
    try:
        for page in opened:
            text = page.get_text()
            assert "内部资料" not in text
            assert "BODY CONTENT" in text
    finally:
        opened.close()


def test_add_watermark_supports_chinese(tmp_path):
    pdf = tmp_path / "in.pdf"
    _make_pdf(pdf)
    out = tmp_path / "out.pdf"

    add_watermark([pdf], out, {"text": "内部资料", "opacity": "20"})

    assert "内部资料" in _extract(out)


def test_add_watermark_requires_text(tmp_path):
    pdf = tmp_path / "in.pdf"
    _make_pdf(pdf)
    with pytest.raises(InvalidOperationInputError, match="text"):
        add_watermark([pdf], tmp_path / "out.pdf", {})


def test_operations_have_ui_categories():
    """界面按分类分组展示，所有操作都必须有明确分类（不能落到"其他"）。"""
    registry = build_operation_registry()
    items = registry.capabilities()
    assert all(item.category and item.category != "其他" for item in items)
    assert {item.category for item in items} == {
        "页面与版面",
        "图片处理",
        "压缩与归档",
        "安全与表单",
        "内容编辑",
        "数据抽取",
        "比较与分析",
    }


def test_new_operations_are_registered_and_available():
    registry = build_operation_registry()
    operations = {item.operation for item in registry.capabilities()}
    assert {
        OperationType.ADD_PAGE_NUMBERS,
        OperationType.ROTATE_PDF,
        OperationType.CROP_PDF,
        OperationType.ADD_WATERMARK,
        OperationType.CONTENT_CLEANUP,
        OperationType.MANAGE_PAGES,
    } <= operations


def test_extract_pages_preserves_requested_order(tmp_path):
    import pymupdf

    source = tmp_path / "pages.pdf"
    document = pymupdf.open()
    for label in ("P1", "P2", "P3"):
        document.new_page().insert_text((72, 72), label)
    document.save(source)
    document.close()
    target = tmp_path / "extracted.pdf"

    edit_pages(
        [source],
        target,
        PageEditParams.from_mapping({"action": "extract", "pages": "3,1"}),
    )

    text = _extract(target).replace("\n", "")
    assert text == "P3P1"


def test_corrupt_pdf_operations_raise_business_error_without_internal_details(tmp_path):
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"%PDF-1.4\nthis is not a valid pdf body")
    targets = [
        lambda target: rotate_pdf([bad], target, {"angle": "90"}),
        lambda target: add_page_numbers([bad], target, {}),
        lambda target: edit_pages(
            [bad], target, PageEditParams.from_mapping({"action": "extract", "pages": "1"})
        ),
    ]
    for index, run in enumerate(targets):
        with pytest.raises(InvalidOperationInputError, match="文件可能已损坏") as error:
            run(tmp_path / f"out_{index}.pdf")
        message = str(error.value)
        assert "bad.pdf" in message
        assert "FileDataError" not in message
        assert "storage" not in message and "blobs" not in message
