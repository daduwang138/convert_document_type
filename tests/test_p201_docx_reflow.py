"""P2-01 可重排 Word 渲染器（document_ir/render/docx_reflow.py）的单元验收。"""

from __future__ import annotations

import base64
import io
import zipfile
from pathlib import Path

from docx import Document
from docx.shared import Pt

from convert_tool.infrastructure.document_ir.model import (
    Align,
    Box,
    Caption,
    Cell,
    DocumentModel,
    Evidence,
    Figure,
    Formula,
    ListBlock,
    Page,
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
from convert_tool.infrastructure.document_ir.render.docx_reflow import render_docx, write_docx


def _prov(box: Box, page: int = 0) -> Provenance:
    return Provenance(
        page=page, box=box, source=Source.TEXT_LAYER, evidence=Evidence.RULE, confidence=1.0
    )


def _para(
    text: str,
    *,
    role: ParagraphRole = ParagraphRole.BODY,
    level: int = 0,
    list_level: int = 0,
    box: Box | None = None,
    **kwargs,
) -> Paragraph:
    box = box or Box(72, 100, 400, 112)
    runs = kwargs.pop("runs", (Run(text),))
    return Paragraph(
        runs=tuple(runs),
        provenance=_prov(box),
        role=role,
        level=level,
        list_level=list_level,
        **kwargs,
    )


def _region(region_type: RegionType, block, box: Box | None = None) -> Region:
    box = box or getattr(getattr(block, "provenance", None), "box", Box(72, 100, 400, 112))
    return Region(type=region_type, box=box, evidence=Evidence.RULE, confidence=1.0, block=block)


def _model(regions: list[Region], *, width: float = 595.0, height: float = 842.0) -> DocumentModel:
    page = Page(index=0, width=width, height=height, regions=tuple(regions))
    return DocumentModel(pages=(page,), source_name="test.docx")


def _open_bytes(data: bytes):
    return Document(io.BytesIO(data))


def test_render_docx_heading_styles_outline_and_run_formatting(tmp_path: Path):
    title = Paragraph(
        runs=(Run("1 概述", font="Times New Roman", size=18, bold=True, color=0x1F4E79),),
        provenance=_prov(Box(72, 60, 300, 84)),
        role=ParagraphRole.HEADING,
        level=1,
        align=Align.ALIGN_CENTER,
    )
    sub = Paragraph(
        runs=(Run("1.1 背景", font="Arial", size=14, italic=True),),
        provenance=_prov(Box(72, 90, 260, 108)),
        role=ParagraphRole.HEADING,
        level=2,
    )
    body = Paragraph(
        runs=(
            Run("正文", font="Arial", size=10.5, color=0x112233),
            Run("加粗片段", font="Arial", size=10.5, bold=True),
        ),
        provenance=_prov(Box(72, 120, 500, 134)),
        indent=21.0,
        space_before=6.0,
        line_spacing=16.0,
        align=Align.ALIGN_JUSTIFY,
    )
    model = _model(
        [
            _region(RegionType.TITLE, title, Box(72, 60, 300, 84)),
            _region(RegionType.BODY, sub, Box(72, 90, 260, 108)),
            _region(RegionType.BODY, body, Box(72, 120, 500, 134)),
        ]
    )
    path = write_docx(model, tmp_path / "heading.docx")
    doc = Document(path)
    assert [p.style.name for p in doc.paragraphs] == ["Heading 1", "Heading 2", "Normal"]
    p0 = doc.paragraphs[0]
    assert p0.text == "1 概述"
    run = p0.runs[0]
    assert run.bold is True
    assert run.font.size == Pt(18)
    assert run.font.name == "Times New Roman"
    assert str(run.font.color.rgb) == "1F4E79"
    assert doc.paragraphs[1].runs[0].italic is True
    body_p = doc.paragraphs[2]
    assert body_p.text == "正文加粗片段"
    assert body_p.runs[1].bold is True
    assert body_p.runs[0].font.size == Pt(10.5)
    assert str(body_p.runs[0].font.color.rgb) == "112233"
    assert body_p.paragraph_format.first_line_indent == Pt(21.0)
    assert body_p.paragraph_format.space_before == Pt(6.0)
    assert body_p.paragraph_format.line_spacing == Pt(16.0)
    assert body_p.alignment is not None
    # 页面尺寸与 Normal 样式：模型第一页宽高和首个 run 字体/字号写入文档。
    section = doc.sections[0]
    assert section.page_width == Pt(595.0)
    assert section.page_height == Pt(842.0)
    assert doc.styles["Normal"].font.name == "Times New Roman"


def test_render_docx_multilevel_numbering_for_ordered_and_bullet_lists():
    ordered = [
        _para("1. 第一项", role=ParagraphRole.LIST_ITEM, list_level=0),
        _para("1. 子项", role=ParagraphRole.LIST_ITEM, list_level=1),
        _para("2. 第二项", role=ParagraphRole.LIST_ITEM, list_level=0),
    ]
    bullets = [
        _para("• 要点一", role=ParagraphRole.LIST_ITEM, list_level=0),
        _para("• 要点二", role=ParagraphRole.LIST_ITEM, list_level=0),
    ]
    regions = [_region(RegionType.LIST, p) for p in ordered]
    regions += [_region(RegionType.BODY, _para("间隔正文"))]
    regions += [_region(RegionType.LIST, p) for p in bullets]
    model = _model(regions)
    doc = _open_bytes(render_docx(model))
    list_paragraphs = [
        p for p in doc.paragraphs if p._p.pPr is not None and p._p.pPr.numPr is not None
    ]
    assert len(list_paragraphs) == 5
    assert [p.text for p in list_paragraphs] == ["第一项", "子项", "第二项", "要点一", "要点二"]
    ordered_num_ids = {p._p.pPr.numPr.numId.val for p in list_paragraphs[:3]}
    bullet_num_ids = {p._p.pPr.numPr.numId.val for p in list_paragraphs[3:]}
    assert len(ordered_num_ids) == 1 and len(bullet_num_ids) == 1
    assert ordered_num_ids != bullet_num_ids
    illegal_levels = [p._p.pPr.numPr.ilvl.val for p in list_paragraphs[:3]]
    assert illegal_levels == [0, 1, 0]
    numbering = doc.part.numbering_part.element
    abstract_nums = numbering.findall(
        "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}abstractNum"
    )
    assert len(abstract_nums) >= 2
    num_formats = {
        el.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val")
        for el in numbering.iter(
            "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}numFmt"
        )
    }
    assert {"decimal", "bullet"} <= num_formats
    assert any(
        el.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val", "").startswith(
            "%1."
        )
        for el in numbering.iter(
            "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}lvlText"
        )
    )


def test_render_docx_list_block_and_restart_numbering_between_groups():
    block1 = ListBlock(
        items=(
            _para("1. A", role=ParagraphRole.LIST_ITEM),
            _para("2. B", role=ParagraphRole.LIST_ITEM),
        ),
        provenance=_prov(Box(72, 100, 400, 140)),
        ordered=True,
    )
    block2 = ListBlock(
        items=(_para("1. C", role=ParagraphRole.LIST_ITEM),),
        provenance=_prov(Box(72, 200, 400, 220)),
        ordered=True,
    )
    model = _model(
        [
            _region(RegionType.LIST, block1, Box(72, 100, 400, 140)),
            _region(RegionType.BODY, _para("中间段落"), Box(72, 160, 400, 172)),
            _region(RegionType.LIST, block2, Box(72, 200, 400, 220)),
        ]
    )
    doc = _open_bytes(render_docx(model))
    num_ids = [
        p._p.pPr.numPr.numId.val
        for p in doc.paragraphs
        if p._p.pPr is not None and p._p.pPr.numPr is not None
    ]
    assert num_ids[0] == num_ids[1]
    assert num_ids[2] != num_ids[0]
    assert [p.text for p in doc.paragraphs if p.text] == ["A", "B", "中间段落", "C"]


def test_render_docx_table_style_merges_header_widths_heights_and_caption():
    cells = (
        Cell("表头A", 0, 0, col_span=2, is_header=True),
        Cell("表头B", 0, 2, is_header=True),
        Cell("纵向合并", 1, 0, row_span=2),
        Cell("b1", 1, 1),
        Cell("c1", 1, 2),
        Cell("b2", 2, 1),
        Cell("c2", 2, 2),
    )
    table = Table(
        rows=3,
        cols=3,
        cells=cells,
        provenance=_prov(Box(72, 200, 452, 320)),
        header_rows=1,
        caption=_para("表 1 测试表", role=ParagraphRole.CAPTION),
        column_widths=(120.0, 130.0, 130.0),
        row_heights=(24.0, 48.0, 48.0),
    )
    model = _model([_region(RegionType.TABLE, table, Box(72, 200, 452, 320))])
    doc = _open_bytes(render_docx(model))
    assert doc.paragraphs[0].style.name == "Caption"
    assert doc.paragraphs[0].text == "表 1 测试表"
    assert len(doc.tables) == 1
    word_table = doc.tables[0]
    assert word_table.style.name == "Table Grid"
    xml = word_table._tbl.xml
    assert "gridSpan" in xml
    assert "vMerge" in xml
    assert "tblHeader" in xml
    assert "trHeight" in xml
    assert "tblLayout" in xml
    assert len(word_table.rows) == 3 and len(word_table.columns) == 3
    # 合并后的表头与纵向单元格可编辑且文本正确
    assert word_table.cell(0, 0).text == "表头A"
    assert word_table.cell(0, 2).text == "表头B"
    assert word_table.cell(1, 0).text == "纵向合并"
    assert word_table.cell(2, 0).text == "纵向合并"
    assert word_table.cell(2, 2).text == "c2"
    # 列宽写入 tblGrid（120pt=2400 twips 等）
    grid_cols = word_table.columns
    assert abs(grid_cols[0].width.pt - 120.0) < 1.0
    assert abs(grid_cols[1].width.pt - 130.0) < 1.0
    assert abs(word_table.rows[0].height.pt - 24.0) < 1.0


def test_render_docx_header_footer_and_excludes_from_body():
    header = _para("测试报告页眉", role=ParagraphRole.HEADER, box=Box(72, 20, 200, 32))
    footer = _para("第 1 页 页脚", role=ParagraphRole.FOOTER, box=Box(72, 810, 200, 822))
    body = _para("正文内容")
    pages = []
    for page_index in range(4):
        pages.append(
            Page(
                index=page_index,
                width=595,
                height=842,
                regions=(
                    _region(RegionType.HEADER, header, Box(72, 20, 200, 32)),
                    _region(RegionType.BODY, body),
                    _region(RegionType.FOOTER, footer, Box(72, 810, 200, 822)),
                ),
            )
        )
    model = DocumentModel(pages=tuple(pages), source_name="hdr.pdf")
    doc = _open_bytes(render_docx(model))
    section = doc.sections[0]
    assert section.header.paragraphs[0].text == "测试报告页眉"
    assert section.footer.paragraphs[0].text == "第 1 页 页脚"
    assert [p.text for p in doc.paragraphs if p.text] == ["正文内容"] * 4


def test_render_docx_first_page_without_header_uses_different_first_page():
    """首页没有页眉、其余页重复出现时，写入不同首页页眉，避免首屏误加页眉。"""
    header = _para("Running Header", role=ParagraphRole.HEADER, box=Box(72, 20, 200, 32))
    body = _para("正文内容")
    pages = []
    for page_index in range(4):
        regions = [_region(RegionType.BODY, body)]
        if page_index > 0:
            regions.insert(0, _region(RegionType.HEADER, header, Box(72, 20, 200, 32)))
        pages.append(Page(index=page_index, width=595, height=842, regions=tuple(regions)))
    model = DocumentModel(pages=tuple(pages), source_name="first.pdf")
    doc = _open_bytes(render_docx(model))
    section = doc.sections[0]
    assert section.different_first_page_header_footer is True
    assert section.header.paragraphs[0].text == "Running Header"
    assert not [p for p in section.first_page_header.paragraphs if p.text.strip()]


def test_render_docx_varying_page_numbers_not_promoted_as_static_footer():
    """逐页变化的页码（第1页/第2页）不能写成固定页脚文本。"""
    body = _para("正文内容")
    pages = []
    for page_index in range(4):
        footer = _para(
            f"第{page_index + 1}页",
            role=ParagraphRole.FOOTER,
            box=Box(280, 810, 340, 822),
        )
        pages.append(
            Page(
                index=page_index,
                width=595,
                height=842,
                regions=(
                    _region(RegionType.BODY, body),
                    _region(RegionType.FOOTER, footer, Box(280, 810, 340, 822)),
                ),
            )
        )
    model = DocumentModel(pages=tuple(pages), source_name="numbers.pdf")
    doc = _open_bytes(render_docx(model))
    section = doc.sections[0]
    assert not [p for p in section.footer.paragraphs if p.text.strip()]
    assert not [p for p in doc.paragraphs if p.text.strip() == "第1页"]


def test_render_docx_isolated_footer_line_is_kept_as_body():
    """孤立的页底行不提升为 Word 页脚，按正文保留，避免正文丢失。"""
    footer = _para("某一页独有的页底正文", role=ParagraphRole.FOOTER, box=Box(72, 810, 300, 822))
    body = _para("正文内容")
    pages = []
    for page_index in range(4):
        regions = [_region(RegionType.BODY, body)]
        if page_index == 0:
            regions.append(_region(RegionType.FOOTER, footer, Box(72, 810, 300, 822)))
        pages.append(Page(index=page_index, width=595, height=842, regions=tuple(regions)))
    model = DocumentModel(pages=tuple(pages), source_name="isolated.pdf")
    doc = _open_bytes(render_docx(model))
    section = doc.sections[0]
    assert not [p for p in section.footer.paragraphs if p.text.strip()]
    assert any("某一页独有的页底正文" in p.text for p in doc.paragraphs)


def test_render_docx_figure_caption_and_embedded_image():
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (20, 10), (255, 0, 0)).save(buffer, format="PNG")
    data_uri = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
    figure = Figure(
        image_ref=data_uri,
        provenance=_prov(Box(100, 160, 300, 260)),
        image_format="png",
        caption=Caption(text="图 1 测试图", above=False),
    )
    model = _model(
        [
            _region(RegionType.BODY, _para("图前文字")),
            _region(RegionType.FIGURE, figure, Box(100, 160, 300, 260)),
        ]
    )
    doc = _open_bytes(render_docx(model))
    assert doc.paragraphs[-1].style.name == "Caption"
    assert doc.paragraphs[-1].text == "图 1 测试图"
    assert len(doc.inline_shapes) == 1
    assert [p.text for p in doc.paragraphs if p.text][0] == "图前文字"


def test_render_docx_formula_omml_and_plain_fallback():
    omml_formula = Formula(
        text="a/b",
        provenance=_prov(Box(200, 150, 320, 170)),
        display=True,
        latex=r"\frac{a}{b}",
    )
    plain_formula = Formula(
        text="x = y + 1",
        provenance=_prov(Box(200, 190, 320, 208)),
        display=True,
    )
    model = _model(
        [
            _region(RegionType.FORMULA, omml_formula, Box(200, 150, 320, 170)),
            _region(RegionType.FORMULA, plain_formula, Box(200, 190, 320, 208)),
        ]
    )
    data = render_docx(model)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    assert "oMath" in xml
    assert "m:f" in xml
    doc = _open_bytes(data)
    assert "x = y + 1" in [p.text for p in doc.paragraphs]


def test_table_geometry_fields_roundtrip_and_backward_compatible_dict():
    table = Table(
        rows=1,
        cols=2,
        cells=(Cell("a", 0, 0), Cell("b", 0, 1)),
        provenance=_prov(Box(0, 0, 100, 20)),
        column_widths=(40.0, 60.0),
        row_heights=(20.0,),
    )
    model = _model([_region(RegionType.TABLE, table, Box(0, 0, 100, 20))])
    payload = model_to_dict(model)
    restored = model_from_dict(payload)
    restored_table = restored.pages[0].regions[0].block
    assert isinstance(restored_table, Table)
    assert restored_table.column_widths == (40.0, 60.0)
    assert restored_table.row_heights == (20.0,)
    # 旧版本 JSON 没有新字段时按默认空元组还原，不报错。
    raw_table = payload["pages"][0]["regions"][0]["block"]
    raw_table.pop("column_widths")
    raw_table.pop("row_heights")
    legacy = model_from_dict(payload)
    legacy_table = legacy.pages[0].regions[0].block
    assert isinstance(legacy_table, Table)
    assert legacy_table.column_widths == ()
    assert legacy_table.row_heights == ()


def test_render_docx_overlapping_spans_are_shrunk_to_valid_rectangle():
    table = Table(
        rows=3,
        cols=3,
        cells=(
            Cell("纵向跨行", 0, 1, row_span=3),
            Cell("横行文字", 1, 0, col_span=3),
            Cell("右上", 0, 2),
            Cell("右下", 2, 2),
        ),
        provenance=_prov(Box(0, 0, 120, 60)),
    )
    doc = _open_bytes(render_docx(_model([_region(RegionType.TABLE, table, Box(0, 0, 120, 60))])))
    xml = doc.tables[0]._tbl.xml
    assert "纵向跨行" in xml and "横行文字" in xml and "右上" in xml
    # 不再产生重叠合并导致 python-docx InvalidSpanError，且纵向跨行合并保留。
    assert "vMerge" in xml


def test_render_docx_strips_illegal_xml_control_characters():
    bad_body = _para("正文\x00含控制\x0b字符\x1f")
    table = Table(
        rows=1,
        cols=1,
        cells=(Cell("表\x0c格\x00内容", 0, 0),),
        provenance=_prov(Box(0, 0, 100, 20)),
    )
    model = _model(
        [
            _region(RegionType.BODY, bad_body),
            _region(RegionType.TABLE, table, Box(0, 0, 100, 20)),
        ]
    )
    doc = _open_bytes(render_docx(model))
    assert doc.paragraphs[0].text == "正文含控制字符"
    assert doc.tables[0].cell(0, 0).text == "表格内容"


def test_write_docx_creates_parent_directory(tmp_path: Path):
    target = tmp_path / "nested" / "out.docx"
    model = _model([_region(RegionType.BODY, _para("hello"))])
    result = write_docx(model, target)
    assert result == target
    assert target.is_file() and zipfile.is_zipfile(target)


def test_docx_evaluator_reads_roles_and_scores_continuous_stream(tmp_path: Path):
    from tools.eval_docx_reflow import parse_docx, score_docx_stream

    heading = _para("1 概述", role=ParagraphRole.HEADING, level=1, box=Box(72, 60, 300, 80))
    body1 = _para("第一段第一行", box=Box(72, 100, 400, 112))
    body2 = _para("第一段第二行", box=Box(72, 114, 400, 126))
    item = _para("1. 列表项", role=ParagraphRole.LIST_ITEM, list_level=0)
    table = Table(
        rows=2,
        cols=2,
        cells=(
            Cell("项目名称", 0, 0, is_header=True),
            Cell("数量统计", 0, 1, is_header=True),
            Cell("第一项内容", 1, 0),
            Cell("第二项内容", 1, 1),
        ),
        provenance=_prov(Box(72, 200, 300, 240)),
        header_rows=1,
    )
    model = _model(
        [
            _region(RegionType.TITLE, heading),
            _region(RegionType.BODY, body1),
            _region(RegionType.BODY, body2),
            _region(RegionType.LIST, item),
            _region(RegionType.TABLE, table, Box(72, 200, 300, 240)),
        ]
    )
    path = write_docx(model, tmp_path / "stream.docx")
    units, cells, stats = parse_docx(path)
    assert [(u["role"], u["level"]) for u in units] == [
        ("heading", 1),
        ("body", 0),
        ("body", 0),
        ("list", 0),
    ]
    assert cells == ["项目名称", "数量统计", "第一项内容", "第二项内容"]
    assert stats["all_editable"] is True
    assert stats["tables"] == 1

    gt = {
        "pages": [
            {
                "page": 0,
                "lines": ["1 概述", "第一段第一行", "第一段第二行", "1 列表项"],
                "roles": ["heading", "body", "body", "list"],
                "levels": [1, 0, 0, 0],
                "para_valid": [0, 1, 2],
                "para_break": [0, 2],
                "order_valid": [[1, 2]],
                "order_discordant": [],
            }
        ],
        "table_cells": ["项目名称", "数量统计", "第一项内容", "第二项内容"],
    }
    result = score_docx_stream(gt, units, cells)
    assert result["confusion"] == {"heading>heading": 1, "body>body": 2, "list>list": 1}
    # 模型把两行正文存成两个 Paragraph 块，写出后是两个 Word 段落；第二行处 GT 说不断段 → 1 个误断段。
    assert result["para_tp"] == 2 and result["para_fp"] == 1 and result["para_fn"] == 0
    assert result["order_conc"] == 1 and result["order_valid"] == 1
    assert result["cell_gt"] == 4 and result["cell_tp"] == 4
