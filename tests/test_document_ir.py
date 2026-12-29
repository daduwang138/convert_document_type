"""语义文档模型：来源信息、阅读顺序与 JSON 往返。"""

from __future__ import annotations

import json

import pytest

from convert_tool.infrastructure.document_ir import (
    Align,
    Box,
    Caption,
    Cell,
    CharBox,
    DocumentModel,
    Evidence,
    Figure,
    Formula,
    Line,
    ListBlock,
    Page,
    PageKind,
    Paragraph,
    ParagraphRole,
    Provenance,
    Region,
    RegionType,
    Run,
    Source,
    Table,
    model_from_dict,
    model_to_dict,
)


def _provenance(page: int = 0, confidence: float = 0.9) -> Provenance:
    return Provenance(
        page=page,
        box=Box(50.0, 60.0 + page, 540.0, 80.0),
        source=Source.TEXT_LAYER,
        evidence=Evidence.RULE,
        confidence=confidence,
    )


def _sample() -> DocumentModel:
    heading = Paragraph(
        runs=(Run("第一章 总则", size=16.0, bold=True),),
        provenance=_provenance(),
        role=ParagraphRole.HEADING,
        level=1,
        align=Align.ALIGN_CENTER,
    )
    body = Paragraph(
        runs=(Run("为了规范数据处理活动"), Run("，制定本法。", italic=True)),
        provenance=_provenance(1),
        indent=24.0,
        space_before=0.0,
        line_spacing=28.0,
        align=Align.ALIGN_JUSTIFY,
    )
    items = ListBlock(
        items=(
            Paragraph(
                runs=(Run("第一项"),),
                provenance=_provenance(2),
                role=ParagraphRole.LIST_ITEM,
                list_level=0,
            ),
            Paragraph(
                runs=(Run("第二项"),),
                provenance=_provenance(3),
                role=ParagraphRole.LIST_ITEM,
                list_level=1,
            ),
        ),
        provenance=_provenance(2),
        ordered=True,
    )
    caption = Paragraph(
        runs=(Run("表 1 示例"),),
        provenance=_provenance(4),
        role=ParagraphRole.CAPTION,
        align=Align.ALIGN_CENTER,
    )
    table = Table(
        rows=2,
        cols=3,
        cells=(
            Cell("名称", 0, 0, is_header=True),
            Cell("数值", 0, 1, col_span=2, is_header=True),
            Cell("甲", 1, 0),
            Cell("合计", 1, 1, col_span=2),
        ),
        provenance=_provenance(4),
        header_rows=1,
        caption=caption,
    )
    figure = Figure(
        image_ref="blob:abc",
        provenance=_provenance(5),
        caption=Caption("图 1 示意", above=False),
        image_format="png",
    )
    formula = Formula(
        text="x = (-b ± √(b²-4ac)) / 2a",
        provenance=_provenance(6, 0.6),
        display=True,
        latex="x = \\frac{-b \\pm \\sqrt{b^2-4ac}}{2a}",
        label="(1)",
    )
    regions = (
        Region(RegionType.TITLE, Box(50, 60, 540, 80), Evidence.RULE, 0.9, heading),
        Region(RegionType.BODY, Box(50, 90, 540, 120), Evidence.RULE, 0.95, body),
        Region(RegionType.LIST, Box(50, 130, 540, 170), Evidence.BOTH, 0.9, items),
        Region(RegionType.TABLE, Box(50, 180, 540, 260), Evidence.RULE, 0.9, table),
        Region(RegionType.FIGURE, Box(50, 270, 540, 360), Evidence.MODEL, 0.8, figure),
        Region(RegionType.FORMULA, Box(50, 370, 540, 400), Evidence.RULE, 0.6, formula),
        Region(RegionType.SEAL, Box(400, 700, 500, 780), Evidence.MODEL, 0.7),
    )
    page = Page(index=0, width=595.0, height=842.0, regions=regions, kind=PageKind.MIXED)
    return DocumentModel(pages=(page,), source_name="示例.pdf")


def test_blocks_keep_reading_order():
    kinds = [type(block).__name__ for block in _sample().iter_blocks()]

    assert kinds == ["Paragraph", "Paragraph", "ListBlock", "Table", "Figure", "Formula"]


def test_paragraph_text_and_style():
    heading, body, *_ = _sample().iter_blocks()

    assert heading.text == "第一章 总则"
    assert heading.level == 1
    assert body.text == "为了规范数据处理活动，制定本法。"
    assert body.indent == 24.0
    assert body.line_spacing == 28.0
    assert not body.is_empty


def test_line_joins_characters_and_boxes():
    line = Line(
        chars=(
            CharBox("中", Box(10, 20, 20, 30), (10.0, 30.0), Source.TEXT_LAYER, size=10.0),
            CharBox("文", Box(20, 20, 30, 30), (20.0, 30.0), Source.TEXT_LAYER, size=10.0),
        )
    )

    assert line.text == "中文"
    assert line.box == Box(10, 20, 30, 30)
    assert Line(chars=()).box is None


def test_ocr_characters_mark_estimated_size():
    char = CharBox(
        "A",
        Box(0, 0, 8, 10),
        (0.0, 10.0),
        Source.OCR,
        size=9.0,
        confidence=0.98,
        size_is_estimated=True,
    )

    assert char.source is Source.OCR
    assert char.size_is_estimated is True
    assert char.font is None


def test_json_round_trip_preserves_every_field():
    model = _sample()

    payload = json.loads(json.dumps(model_to_dict(model), ensure_ascii=False))
    restored = model_from_dict(payload)

    assert restored == model
    assert restored.pages[0].regions[2].block.items[1].list_level == 1
    assert restored.pages[0].regions[3].block.cells[1].col_span == 2
    assert restored.pages[0].regions[4].block.caption.above is False
    assert restored.pages[0].regions[5].block.latex == "x = \\frac{-b \\pm \\sqrt{b^2-4ac}}{2a}"


def test_document_model_helpers_round_trip():
    model = _sample()

    assert DocumentModel.from_dict(model.to_dict()) == model


def test_unknown_block_type_is_rejected():
    payload = model_to_dict(_sample())
    payload["pages"][0]["regions"][0]["block"]["_type"] = "Mystery"

    with pytest.raises(TypeError, match="Mystery"):
        model_from_dict(payload)


def test_optional_fields_survive_round_trip():
    model = DocumentModel(
        pages=(
            Page(
                index=0,
                width=100.0,
                height=200.0,
                regions=(Region(RegionType.UNDETERMINED, Box(0, 0, 1, 1), Evidence.RULE, 0.1),),
            ),
        )
    )

    restored = model_from_dict(model_to_dict(model))

    assert restored == model
    assert restored.pages[0].kind is None
    assert restored.pages[0].regions[0].block is None


# ---- P1-03 统一字符数据（CharBox）：文本层与 OCR 同源输入 ----


def test_text_layer_chars_and_source_cache_match_rawdict(tmp_path):
    import pymupdf

    from convert_tool.infrastructure.converters.source_cache import SourceTextCache
    from convert_tool.infrastructure.document_ir import chars_from_rawdict

    pdf = tmp_path / "text_layer.pdf"
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 100), "Hello", fontsize=13, fontname="helv", color=(0.2, 0.3, 0.4))
    page.insert_text((72, 140), "字符单元测试", fontsize=16, fontname="china-s")
    document.save(str(pdf))
    document.close()

    with SourceTextCache(pdf) as cache:
        chars = cache.page_chars(0)
        expected = chars_from_rawdict(cache.page_rawdict(0))

    assert chars == expected
    assert "".join(item.text for item in chars) == "Hello字符单元测试"
    for item in chars:
        assert item.source is Source.TEXT_LAYER
        assert item.font
        assert item.size in {13.0, 16.0}
        assert isinstance(item.color, int)
        assert item.confidence == 1.0
        assert item.size_is_estimated is False
        # origin 必须落在字符框底部附近（精确基线，不是文本框中心）
        assert item.box.y0 < item.origin[1] <= item.box.y1 + 0.01
    chinese = [item for item in chars if item.text in "字符单元测试"]
    assert {round(item.origin[1], 1) for item in chinese} == {140.0}


def test_ocr_chars_split_line_into_estimated_char_units():
    from convert_tool.domain.value_objects import CoordinateSpace, OcrGeometry, OcrLine
    from convert_tool.infrastructure.document_ir import chars_from_ocr_line

    geometry = OcrGeometry(render_zoom=2.5, space=CoordinateSpace.IMAGE_PIXEL)
    # 像素框 (200,40,500,90) / 2.5 -> PDF 点框 (80,16,200,36)，高 20 点
    line = OcrLine(text="中A 1", bbox=(200.0, 40.0, 500.0, 90.0), confidence=0.87)
    chars = chars_from_ocr_line(line, geometry)

    assert [item.text for item in chars] == ["中", "A", " ", "1"]
    assert chars[0].box.x0 == pytest.approx(80.0)
    assert chars[-1].box.x1 == pytest.approx(200.0)
    for previous, current in zip(chars, chars[1:], strict=False):
        assert previous.box.x1 == pytest.approx(current.box.x0)
        assert current.origin[0] == pytest.approx(current.box.x0)
    for item in chars:
        assert item.source is Source.OCR
        assert item.origin[1] == pytest.approx(36.0)
        assert item.size == pytest.approx(20.0)
        assert item.size_is_estimated is True
        assert item.font is None and item.color is None
        assert item.confidence == pytest.approx(0.87)
    widths = [item.box.width for item in chars]
    assert widths[0] > widths[1] > widths[2]  # 中文字宽 > 拉丁字母宽 > 空格宽

    # 无行框的 OCR 行不产生字符；PDF_POINT 空间坐标不再缩放。
    assert chars_from_ocr_line(OcrLine(text="无框"), geometry) == ()
    pdf_geometry = OcrGeometry(render_zoom=2.0, space=CoordinateSpace.PDF_POINT)
    direct = chars_from_ocr_line(OcrLine(text="中文", bbox=(10, 20, 50, 40)), pdf_geometry)
    assert direct[0].box == Box(10.0, 20.0, 30.0, 40.0)


def test_recognize_chars_and_page_helpers():
    from convert_tool.domain.value_objects import (
        CoordinateSpace,
        OcrGeometry,
        OcrLine,
        OcrPage,
        OcrStatus,
    )
    from convert_tool.infrastructure.document_ir import chars_from_ocr_lines
    from convert_tool.infrastructure.ocr.engines import recognize_chars

    class StubEngine:
        def __init__(self) -> None:
            self.status = OcrStatus(engine="stub", available=True)
            self.calls: list[object] = []

        def recognize(self, document, on_page=None):
            self.calls.append((document, on_page))
            if on_page is not None:
                on_page(1, 2)
                on_page(2, 2)
            geom = OcrGeometry(render_zoom=2.0, space=CoordinateSpace.IMAGE_PIXEL)
            return (
                OcrPage(page=0, boxes=(OcrLine("第一行", (20, 20, 100, 40), 0.9),), geometry=geom),
                OcrPage(page=1, boxes=(OcrLine("第二页", (20, 20, 100, 40), 0.8),), geometry=geom),
            )

    progress: list[tuple[int, int]] = []
    result = recognize_chars(StubEngine(), object(), on_page=lambda a, b: progress.append((a, b)))  # type: ignore[arg-type]

    assert len(result) == 2
    assert "".join(c.text for c in result[0]) == "第一行"
    assert result[0][0].box.x0 == pytest.approx(10.0)
    assert result[0][0].box.y0 == pytest.approx(10.0)
    assert result[0][0].box.width == pytest.approx(40.0 / 3)
    assert progress == [(1, 2), (2, 2)]
    # 支持调用方传入排好序的行（供 P1-04 阅读顺序接入）
    reordered = chars_from_ocr_lines(
        [OcrLine("乙", (50, 0, 60, 10)), OcrLine("甲", (10, 0, 20, 10))],
        OcrGeometry(),
    )
    assert [c.text for c in reordered] == ["乙", "甲"]


def test_text_layer_and_200dpi_scan_produce_consistent_characters(tmp_path):
    """P1-03 验收：同一 PDF 与其 200 dpi 扫描版的字符文本与坐标一致（字号为高度估算）。"""
    pymupdf = pytest.importorskip("pymupdf")
    pytest.importorskip("rapidocr_onnxruntime")

    from convert_tool.infrastructure.converters.source_cache import SourceTextCache
    from convert_tool.infrastructure.document_ir import chars_from_ocr_line
    from convert_tool.infrastructure.ocr.engines import RapidOcrEngine

    expected_lines = [
        ("统一字符数据测试", 16.0, "china-s", 72.0, 100.0),
        ("页面坐标保持一致", 16.0, "china-s", 72.0, 145.0),
        ("识别结果转换单元", 14.0, "china-s", 72.0, 188.0),
        ("20261229000123", 14.0, "helv", 72.0, 230.0),
    ]
    original_path = tmp_path / "original.pdf"
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    for text, size, font, x, y in expected_lines:
        page.insert_text((x, y), text, fontsize=size, fontname=font)
    doc.save(str(original_path))

    # 渲染为 200 dpi 图片并组装纯图像扫描版 PDF（不含文本层）。
    zoom = 200 / 72
    scan_path = tmp_path / "scanned_200dpi.pdf"
    scanned = pymupdf.open()
    for source_page in doc:
        pix = source_page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
        target_page = scanned.new_page(width=source_page.rect.width, height=source_page.rect.height)
        target_page.insert_image(target_page.rect, stream=pix.tobytes("png"))
    scanned.save(str(scan_path))
    scanned.close()

    # 确认扫描件确实没有文本层，文本必须全部来自 OCR。
    with pymupdf.open(str(scan_path)) as check_doc:
        assert check_doc[0].get_text("text").strip() == ""

    with SourceTextCache(original_path) as cache:
        text_chars = [item for item in cache.page_chars(0) if not item.text.isspace()]

    engine = RapidOcrEngine(render_zoom=zoom)
    ocr_pages = engine.recognize(scan_path)
    ocr_lines = list(ocr_pages[0].boxes)

    # 按行文本精确匹配（样本行无内部空格，避免 OCR 空格合并策略影响字符对齐）。
    offset = 0
    max_x_err = 0.0
    max_baseline_err = 0.0
    max_size_err = 0.0
    for text, size, _font, _x, _y in expected_lines:
        matched_line = next((line for line in ocr_lines if line.text == text), None)
        assert matched_line is not None, f"OCR 未识别出预期行：{text!r}"
        count = len(text)
        line_text_chars = text_chars[offset : offset + count]
        assert "".join(c.text for c in line_text_chars) == text
        offset += count

        ocr_chars = chars_from_ocr_line(matched_line, ocr_pages[0].geometry)
        assert "".join(c.text for c in ocr_chars) == text
        assert len(line_text_chars) == len(ocr_chars) == count
        for tl_char, ocr_char in zip(line_text_chars, ocr_chars, strict=True):
            assert ocr_char.text == tl_char.text
            assert ocr_char.source is Source.OCR and ocr_char.size_is_estimated is True
            x_err = abs(ocr_char.box.x0 - tl_char.box.x0)
            baseline_err = abs(ocr_char.origin[1] - tl_char.origin[1])
            size_err = abs((ocr_char.size or 0.0) - (tl_char.size or size))
            max_x_err = max(max_x_err, x_err)
            max_baseline_err = max(max_baseline_err, baseline_err)
            max_size_err = max(max_size_err, size_err)
            assert x_err <= 4.0, f"字符左边界偏差过大: {x_err:.2f} pt ({text})"
            assert baseline_err <= 5.0, f"基线近似偏差过大: {baseline_err:.2f} pt ({text})"
            # 字号允许偏差：OCR 用行框高度估算（实测误差通常在 1.5 pt 内）
            assert size_err <= 3.5, f"估算字号偏差过大: {size_err:.2f} pt ({text})"

    print(
        f"\nP1-03 实测最大偏差：左边界 x={max_x_err:.2f}pt，"
        f"基线近似 y={max_baseline_err:.2f}pt，估算字号={max_size_err:.2f}pt"
    )
