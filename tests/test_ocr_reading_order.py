"""OCR 结果的栏级阅读顺序：双栏扫描件不再左右栏交错。"""

from __future__ import annotations

from convert_tool.domain.value_objects import OcrGeometry, OcrLine, OcrPage
from convert_tool.infrastructure.converters.scanned_pdf import ordered_page_boxes


def _page(boxes, lines=None, zoom: float = 1.0) -> OcrPage:
    return OcrPage(
        page=1,
        lines=tuple(box.text for box in boxes) if lines is None else tuple(lines),
        boxes=tuple(boxes),
        geometry=OcrGeometry(render_zoom=zoom),
    )


def test_two_column_scan_is_read_left_column_first():
    # 引擎按识别顺序返回，左右栏交错：左1 右1 左2 右2 …
    boxes = [
        OcrLine("左栏第一段", (60, 100, 280, 120)),
        OcrLine("右栏第一段", (320, 100, 560, 120)),
        OcrLine("左栏第二段", (60, 130, 280, 150)),
        OcrLine("右栏第二段", (320, 130, 560, 150)),
        OcrLine("左栏第三段", (60, 160, 280, 180)),
        OcrLine("右栏第三段", (320, 160, 560, 180)),
    ]
    ordered = [box.text for box in ordered_page_boxes(_page(boxes))]
    assert ordered == [
        "左栏第一段",
        "左栏第二段",
        "左栏第三段",
        "右栏第一段",
        "右栏第二段",
        "右栏第三段",
    ]


def test_single_column_scan_keeps_vertical_order():
    boxes = [
        OcrLine("第三行", (60, 160, 500, 180)),
        OcrLine("第一行", (60, 100, 500, 120)),
        OcrLine("第四行", (60, 190, 500, 210)),
        OcrLine("第二行", (60, 130, 500, 150)),
    ]
    ordered = [box.text for box in ordered_page_boxes(_page(boxes))]
    assert ordered == ["第一行", "第二行", "第三行", "第四行"]


def test_few_lines_keep_engine_order():
    boxes = [
        OcrLine("右", (320, 100, 560, 120)),
        OcrLine("左", (60, 100, 280, 120)),
        OcrLine("尾", (60, 200, 560, 220)),
    ]
    ordered = [box.text for box in ordered_page_boxes(_page(boxes))]
    assert ordered == ["右", "左", "尾"]


def test_missing_bbox_keeps_engine_order():
    boxes = [
        OcrLine("第一行", None),
        OcrLine("第二行", (60, 100, 500, 120)),
        OcrLine("第三行", (60, 130, 500, 150)),
        OcrLine("第四行", (60, 160, 500, 180)),
    ]
    ordered = [box.text for box in ordered_page_boxes(_page(boxes))]
    assert ordered == ["第一行", "第二行", "第三行", "第四行"]


def test_blank_lines_are_dropped_and_text_only_pages_still_work():
    boxes = [OcrLine("有字", (60, 100, 500, 120)), OcrLine("   ", (60, 130, 500, 150))]
    assert [box.text for box in ordered_page_boxes(_page(boxes))] == ["有字"]

    text_only = OcrPage(page=1, lines=("甲", "乙"), boxes=())
    assert [box.text for box in ordered_page_boxes(text_only)] == ["甲", "乙"]


def test_pixel_coordinates_are_normalized_before_column_split():
    # 像素坐标（render_zoom=2）两张栏的间距在归一化后仍应被识别为双栏
    boxes = [
        OcrLine("左1", (120, 200, 560, 240)),
        OcrLine("右1", (640, 200, 1120, 240)),
        OcrLine("左2", (120, 260, 560, 300)),
        OcrLine("右2", (640, 260, 1120, 300)),
    ]
    page = _page(boxes, zoom=2.0)
    ordered = [box.text for box in ordered_page_boxes(page)]
    assert ordered == ["左1", "左2", "右1", "右2"]


def test_multi_column_newspaper_keeps_engine_order():
    # 五栏报纸版面：两栏模型会把行序搅乱（左边缘回跳变多），必须保留引擎顺序
    boxes = []
    for row in range(6):
        for column in range(5):
            boxes.append(
                OcrLine(
                    f"r{row}c{column}",
                    (40 + column * 115, 100 + row * 30, 40 + column * 115 + 105, 120 + row * 30),
                )
            )
    engine_order = [box.text for box in boxes]
    ordered = [box.text for box in ordered_page_boxes(_page(boxes))]
    assert ordered == engine_order
