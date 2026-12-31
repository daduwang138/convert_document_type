"""P2-04 页眉页脚/图注/脚注：脚注识别、引用对应与 Word 原生脚注渲染。"""

from __future__ import annotations

import io
import zipfile

from docx import Document

from convert_tool.infrastructure.document_ir.assemble import _attach_captions
from convert_tool.infrastructure.document_ir.footnotes import (
    attach_footnotes,
    footnote_body,
    footnote_marker,
)
from convert_tool.infrastructure.document_ir.model import (
    Box,
    Cell,
    CharBox,
    DocumentModel,
    Evidence,
    Figure,
    Footnote,
    Line,
    Page,
    Paragraph,
    ParagraphRole,
    Provenance,
    Region,
    RegionType,
    Run,
    Source,
    Table,
)
from convert_tool.infrastructure.document_ir.render.docx_reflow import render_docx


def _paragraph(
    runs: list[Run], *, role: ParagraphRole = ParagraphRole.BODY, page: int = 0, y: float = 0
) -> Paragraph:
    box = Box(72, y, 500, y + 12)
    return Paragraph(
        runs=tuple(runs),
        provenance=Provenance(
            page=page,
            box=box,
            source=Source.TEXT_LAYER,
            evidence=Evidence.RULE,
            confidence=0.9,
        ),
        role=role,
    )


def _region(
    paragraph: Paragraph,
    region_type: RegionType = RegionType.BODY,
    *,
    y: float = 0,
) -> Region:
    return Region(
        type=region_type,
        box=Box(72, y, 500, y + 12),
        evidence=Evidence.RULE,
        confidence=0.9,
        block=paragraph,
    )


def test_footnote_marker_and_body() -> None:
    assert footnote_marker("[1] 数据来源：国家统计局") == "[1]"
    assert footnote_body("[1] 数据来源：国家统计局") == "数据来源：国家统计局"
    assert footnote_marker("① 注：仅统计规模以上企业") == "①"
    assert footnote_marker("正文没有脚注标记") is None


def test_attach_footnote_matches_superscript_reference_run() -> None:
    body = _paragraph(
        [
            Run("正文方法", size=10.5),
            Run("1", size=7.0),
            Run("。", size=10.5),
        ]
    )
    footer = _paragraph(
        [Run("[1] 数据来源：国家统计局", size=9.0)],
        role=ParagraphRole.FOOTER,
        y=800,
    )
    regions = [
        _region(body, RegionType.BODY, y=100),
        _region(footer, RegionType.FOOTER, y=800),
    ]

    updated = attach_footnotes(regions, page_index=0)

    anchor = updated[0].block
    assert isinstance(anchor, Paragraph)
    assert len(anchor.footnotes) == 1
    note = anchor.footnotes[0]
    assert note.marker == "[1]"
    assert note.reference_run == 1
    assert note.paragraph.role is ParagraphRole.FOOTNOTE
    assert updated[1].type is RegionType.FOOTNOTE


def test_attach_footnote_keeps_unmatched_footer() -> None:
    body = _paragraph([Run("正文没有上标引用", size=10.5)])
    footer = _paragraph(
        [Run("[2] 这是一条参考文献", size=8.0)],
        role=ParagraphRole.FOOTER,
        y=800,
    )
    regions = [
        _region(body, RegionType.BODY, y=100),
        _region(footer, RegionType.FOOTER, y=800),
    ]

    updated = attach_footnotes(regions, page_index=0)

    anchor = updated[0].block
    assert isinstance(anchor, Paragraph) and anchor.footnotes == ()
    assert updated[1].type is RegionType.FOOTER


def test_model_roundtrip_keeps_footnotes() -> None:
    footnote = Footnote(
        marker="[1]",
        paragraph=_paragraph([Run("[1] 脚注正文", size=9.0)], role=ParagraphRole.FOOTNOTE),
        reference_run=1,
    )
    body = _paragraph([Run("正文", size=10.5), Run("1", size=7.0), Run("。", size=10.5)])
    body = Paragraph(
        runs=body.runs,
        provenance=body.provenance,
        footnotes=(footnote,),
    )
    model = DocumentModel(
        pages=(
            Page(
                index=0,
                width=595,
                height=842,
                regions=(
                    _region(body, RegionType.BODY),
                    _region(footnote.paragraph, RegionType.FOOTNOTE, y=800),
                ),
            ),
        ),
        source_name="notes.pdf",
    )

    restored = DocumentModel.from_dict(model.to_dict())

    restored_anchor = restored.pages[0].regions[0].block
    assert isinstance(restored_anchor, Paragraph)
    assert len(restored_anchor.footnotes) == 1
    assert restored_anchor.footnotes[0].marker == "[1]"
    assert restored_anchor.footnotes[0].reference_run == 1
    assert restored_anchor.footnotes[0].paragraph.text == "[1] 脚注正文"


def test_render_docx_writes_native_footnote_part() -> None:
    note = Footnote(
        marker="[1]",
        paragraph=_paragraph(
            [Run("[1] 数据来源：国家统计局", size=9.0)], role=ParagraphRole.FOOTNOTE
        ),
        reference_run=1,
    )
    body = _paragraph(
        [Run("正文方法", size=10.5), Run("1", size=7.0), Run("。", size=10.5)]
    )
    body = Paragraph(runs=body.runs, provenance=body.provenance, footnotes=(note,))
    model = DocumentModel(
        pages=(
            Page(
                index=0,
                width=595,
                height=842,
                regions=(
                    _region(body, RegionType.BODY, y=100),
                    _region(note.paragraph, RegionType.FOOTNOTE, y=800),
                ),
            ),
        ),
        source_name="notes.pdf",
    )

    payload = render_docx(model)

    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        names = set(archive.namelist())
        assert "word/footnotes.xml" in names
        footnotes_xml = archive.read("word/footnotes.xml").decode("utf-8")
        document_xml = archive.read("word/document.xml").decode("utf-8")
        rels_xml = archive.read("word/_rels/document.xml.rels").decode("utf-8")
        content_types = archive.read("[Content_Types].xml").decode("utf-8")

    assert "数据来源：国家统计局" in footnotes_xml
    assert 'w:footnoteReference w:id="1"' in document_xml
    assert "relationships/footnotes" in rels_xml and 'Target="footnotes.xml"' in rels_xml
    assert "footnotes+xml" in content_types
    assert "数据来源：国家统计局" not in document_xml

    reopened = Document(io.BytesIO(payload))
    body_text = "\n".join(paragraph.text for paragraph in reopened.paragraphs)
    assert "正文方法" in body_text
    assert "数据来源：国家统计局" not in body_text


def _line(text: str, box: Box) -> Line:
    return Line(
        chars=tuple(
            CharBox(
                text=char,
                box=Box(box.x0 + i, box.y0, box.x0 + i + 1, box.y1),
                origin=(box.x0 + i, box.y1),
                source=Source.TEXT_LAYER,
                size=9.0,
            )
            for i, char in enumerate(text)
        )
    )


def _table_block(y: float) -> Table:
    return Table(
        rows=1,
        cols=1,
        cells=(Cell("单元格", 0, 0),),
        provenance=Provenance(
            page=0,
            box=Box(72, y, 300, y + 50),
            source=Source.TEXT_LAYER,
            evidence=Evidence.RULE,
            confidence=0.9,
        ),
    )


def _figure_block(y: float) -> Figure:
    return Figure(
        image_ref=None,
        provenance=Provenance(
            page=0,
            box=Box(72, y, 300, y + 50),
            source=Source.TEXT_LAYER,
            evidence=Evidence.RULE,
            confidence=0.9,
        ),
    )


def test_caption_attachment_respects_prefix_target_type() -> None:
    """图注优先配图片、表题优先配表格，不被更近的另一种对象抢走。"""
    figure_region = Region(
        type=RegionType.FIGURE,
        box=Box(72, 100, 300, 150),
        evidence=Evidence.RULE,
        confidence=0.9,
        block=_figure_block(100),
    )
    table_region = Region(
        type=RegionType.TABLE,
        box=Box(72, 180, 300, 230),
        evidence=Evidence.RULE,
        confidence=0.9,
        block=_table_block(180),
    )
    # 图注紧挨表格上方，但前缀是“图”，应跨过更近的表格配给图片。
    caption_box = Box(72, 160, 300, 172)
    caption_region = Region(
        type=RegionType.CAPTION,
        box=caption_box,
        evidence=Evidence.RULE,
        confidence=0.9,
        lines=(_line("图 1 示意图", caption_box),),
    )

    result = _attach_captions([figure_region, table_region, caption_region], 0, Source.TEXT_LAYER)

    assert len(result) == 2
    figure_block = next(
        region.block for region in result if isinstance(region.block, Figure)
    )
    table_block = next(region.block for region in result if isinstance(region.block, Table))
    assert isinstance(figure_block, Figure)
    assert figure_block.caption is not None and figure_block.caption.text == "图 1 示意图"
    assert table_block.caption is None


def test_caption_attachment_does_not_cross_target_type() -> None:
    """只有表格相邻时，“图 1”题注保持独立题注段落，不误挂到表格。"""
    table_region = Region(
        type=RegionType.TABLE,
        box=Box(72, 180, 300, 230),
        evidence=Evidence.RULE,
        confidence=0.9,
        block=_table_block(180),
    )
    caption_box = Box(72, 160, 300, 172)
    caption_region = Region(
        type=RegionType.CAPTION,
        box=caption_box,
        evidence=Evidence.RULE,
        confidence=0.9,
        lines=(_line("图 1 示意图", caption_box),),
    )

    result = _attach_captions([table_region, caption_region], 0, Source.TEXT_LAYER)

    assert len(result) == 2
    table_block = result[0].block
    assert isinstance(table_block, Table) and table_block.caption is None
    assert result[1].type is RegionType.CAPTION
