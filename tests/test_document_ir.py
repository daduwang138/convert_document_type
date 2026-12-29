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
