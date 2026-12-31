"""P1-08：语义文档模型 → Markdown / HTML 渲染（结构、转义、表格网格、组装与配置接入）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pymupdf
import pytest

from convert_tool.config.settings import Settings
from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.factory import (
    ConverterOptions,
    build_converter_registry,
)
from convert_tool.infrastructure.converters.pdf_html import PdfToHtmlConverter
from convert_tool.infrastructure.converters.pdf_markdown import PdfToMarkdownConverter
from convert_tool.infrastructure.document_ir.assemble import (
    _attach_captions,
    _fill_tables,
    _table_from_raw,
    table_from_region_lines,
)
from convert_tool.infrastructure.document_ir.model import (
    Box,
    Caption,
    Cell,
    CharBox,
    DocumentModel,
    Evidence,
    Figure,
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
from convert_tool.infrastructure.document_ir.render import (
    render_html,
    render_markdown,
    render_table,
    table_grid,
)
from tools.eval_render import parse_html, parse_markdown
from tools.structure_sources import ROLE_BODY, ROLE_HEADING, ROLE_LIST

# ---------------------------------------------------------------------------
# 合成模型工具


def _prov(page: int = 0, box: Box | None = None) -> Provenance:
    return Provenance(
        page=page,
        box=box or Box(0, 0, 200, 20),
        source=Source.TEXT_LAYER,
        evidence=Evidence.RULE,
        confidence=0.9,
    )


def _paragraph(
    text: str,
    *,
    role: ParagraphRole = ParagraphRole.BODY,
    level: int = 0,
    list_level: int = 0,
) -> Paragraph:
    return Paragraph(
        runs=(Run(text=text),),
        provenance=_prov(),
        role=role,
        level=level,
        list_level=list_level,
    )


def _region(
    rtype: RegionType,
    block: object | None,
    *,
    box: Box | None = None,
    lines: tuple[Line, ...] = (),
) -> Region:
    return Region(
        type=rtype,
        box=box or Box(10, 10, 300, 40),
        evidence=Evidence.RULE,
        confidence=0.9,
        block=block,  # type: ignore[arg-type]
        lines=lines,
    )


def _line(text: str, x0: float, y0: float, x1: float, y1: float) -> Line:
    box = Box(x0, y0, x1, y1)
    return Line(chars=(CharBox(text=text, box=box, origin=(x0, y1), source=Source.TEXT_LAYER),))


def _sample_model() -> DocumentModel:
    table = Table(
        rows=2,
        cols=2,
        cells=(
            Cell("指标", 0, 0, is_header=True),
            Cell("数值", 0, 1, is_header=True),
            Cell("A|B", 1, 0),
            Cell("0.98", 1, 1),
        ),
        provenance=_prov(),
        header_rows=1,
        caption=_paragraph("表 1 指标", role=ParagraphRole.CAPTION),
    )
    figure = Figure(
        image_ref="data:image/png;base64,AAAA",
        provenance=_prov(),
        caption=Caption(text="图 1 示意", above=False),
    )
    page = Page(
        index=0,
        width=595,
        height=842,
        regions=(
            _region(RegionType.HEADER, _paragraph("页眉文字")),
            _region(
                RegionType.TITLE,
                _paragraph("文档标题", role=ParagraphRole.HEADING, level=1),
            ),
            _region(
                RegionType.BODY,
                _paragraph("章节标题", role=ParagraphRole.HEADING, level=2),
            ),
            _region(RegionType.BODY, _paragraph("正文第一段")),
            _region(RegionType.LIST, _paragraph("1. 第一项", role=ParagraphRole.LIST_ITEM)),
            _region(RegionType.LIST, _paragraph("2. 第二项", role=ParagraphRole.LIST_ITEM)),
            _region(
                RegionType.LIST,
                _paragraph("• 子项 A", role=ParagraphRole.LIST_ITEM, list_level=1),
            ),
            _region(RegionType.TABLE, table),
            _region(RegionType.FIGURE, figure),
            _region(
                RegionType.CAPTION,
                _paragraph("孤立题注", role=ParagraphRole.CAPTION),
            ),
            _region(RegionType.FOOTER, _paragraph("页脚 1")),
        ),
    )
    empty = Page(index=1, width=595, height=842, regions=())
    return DocumentModel(pages=(page, empty), source_name="demo.pdf")


# ---------------------------------------------------------------------------
# 渲染：Markdown / HTML


def test_markdown_renders_heading_list_table_figure_and_skips_page_furniture():
    md = render_markdown(_sample_model())
    pages = md.split("\n\n---\n\n")

    assert len(pages) == 2
    assert pages[1] == ""  # 空页保留占位，页码与源文档一一对应
    page = pages[0]
    assert page.startswith("# 文档标题\n\n## 章节标题\n\n正文第一段")
    assert "1. 第一项\n2. 第二项\n\n  - 子项 A" in page
    assert "表 1 指标\n\n| 指标 | 数值 |\n| --- | --- |\n| A\\|B | 0.98 |" in page
    assert "![图 1 示意](data:image/png;base64,AAAA)\n\n图 1 示意" in page
    assert "孤立题注" in page
    assert "页眉文字" not in md and "页脚 1" not in md


def test_markdown_escapes_block_syntax_at_line_start():
    page = Page(
        index=0,
        width=595,
        height=842,
        regions=(
            _region(RegionType.BODY, _paragraph("# 不是标题")),
            _region(RegionType.BODY, _paragraph("1. 不是列表")),
            _region(RegionType.BODY, _paragraph("- 也不是列表")),
        ),
    )
    md = render_markdown(DocumentModel(pages=(page,)))

    assert "\\# 不是标题" in md
    assert "1\\. 不是列表" in md
    assert "\\- 也不是列表" in md


def test_html_renders_semantic_blocks_and_escapes():
    html = render_html(_sample_model(), title="演示 & 测试")

    assert "<title>演示 &amp; 测试</title>" in html
    assert '<section class="page" data-page="1">' in html
    assert '<section class="page" data-page="2"></section>' in html
    assert "<h1>文档标题</h1>" in html
    assert "<h2>章节标题</h2>" in html
    assert "<ol><li>第一项</li><li>第二项</li></ol>" in html
    assert "<ul><li>子项 A</li></ul>" in html
    assert (
        "<table><caption>表 1 指标</caption>"
        "<thead><tr><th>指标</th><th>数值</th></tr></thead>"
        "<tbody><tr><td>A|B</td><td>0.98</td></tr></tbody></table>"
    ) in html
    assert (
        '<figure class="pdf-figure"><img src="data:image/png;base64,AAAA" alt="图 1 示意">'
        "<figcaption>图 1 示意</figcaption></figure>"
    ) in html
    assert '<p class="caption">孤立题注</p>' in html
    assert "页眉文字" not in html and "页脚 1" not in html


def test_html_nested_lists_build_tree_and_escape_text():
    page = Page(
        index=0,
        width=595,
        height=842,
        regions=(
            _region(RegionType.LIST, _paragraph("• 一 <b>", role=ParagraphRole.LIST_ITEM)),
            _region(
                RegionType.LIST,
                _paragraph("• 一甲 & 乙", role=ParagraphRole.LIST_ITEM, list_level=1),
            ),
            _region(
                RegionType.LIST,
                _paragraph("• 一乙", role=ParagraphRole.LIST_ITEM, list_level=1),
            ),
            _region(RegionType.LIST, _paragraph("• 二", role=ParagraphRole.LIST_ITEM)),
        ),
    )
    html = render_html(DocumentModel(pages=(page,)))

    assert (
        "<ul><li>一 &lt;b&gt;<ul><li>一甲 &amp; 乙</li><li>一乙</li></ul></li><li>二</li></ul>"
    ) in html


def test_html_merged_cells_emit_rowspan_and_colspan():
    table = Table(
        rows=3,
        cols=3,
        cells=(
            Cell("组", 0, 0, row_span=2),
            Cell("项", 0, 1, col_span=2),
            Cell("甲", 1, 1),
            Cell("乙", 1, 2),
            Cell("合计", 2, 0, col_span=3),
        ),
        provenance=_prov(),
        header_rows=1,
    )
    html = render_html(
        DocumentModel(pages=(Page(0, 595, 842, (_region(RegionType.TABLE, table),)),))
    )

    assert '<th rowspan="2">组</th><th colspan="2">项</th>' in html
    assert "<tr><td>甲</td><td>乙</td></tr>" in html
    assert '<tr><td colspan="3">合计</td></tr>' in html


def test_markdown_and_html_parse_to_the_same_structure():
    model = _sample_model()
    md_pages = parse_markdown(render_markdown(model))
    html_pages = parse_html(render_html(model))

    assert len(md_pages) == len(html_pages) == 2
    for md_page, html_page in zip(md_pages, html_pages, strict=True):
        assert md_page["table_cells"] == html_page["table_cells"]
        md_struct = [
            (unit["role"], unit["level"], unit["text"])
            for unit in md_page["units"]
            if unit["role"] in (ROLE_HEADING, ROLE_LIST)
        ]
        html_struct = [
            (unit["role"], unit["level"], unit["text"])
            for unit in html_page["units"]
            if unit["role"] in (ROLE_HEADING, ROLE_LIST)
        ]
        assert md_struct == html_struct
    assert any(
        unit["role"] == ROLE_BODY and unit["text"] == "正文第一段" for unit in md_pages[0]["units"]
    )


# ---------------------------------------------------------------------------
# 表格网格规范化


def test_table_grid_ignores_covered_duplicates_and_drops_empty_columns():
    table = Table(
        rows=2,
        cols=5,
        cells=(
            Cell("合并", 0, 0, col_span=2),
            Cell("重复碎片", 0, 1),  # 落在上一格的跨度里，应被忽略
            Cell("尾列", 0, 3),
            Cell("下", 1, 0),
            Cell("右", 1, 3),
            # 第 4 列整列为空，应裁掉
        ),
        provenance=_prov(),
        header_rows=1,
    )
    grid = table_grid(table)

    assert grid is not None
    # 列下标 0/1（合并格）与 3（尾列）有内容，下标 2 与 4 是空列：保留 3 列并重排下标。
    assert (grid.rows, grid.cols) == (2, 3)
    assert (0, 1) not in grid.cells
    assert grid.cells[(0, 0)].text == "合并" and grid.cells[(0, 0)].col_span == 2
    assert (0, 1) in grid.covered and (1, 1) not in grid.covered
    assert grid.cells[(0, 2)].text == "尾列"

    md = render_table(table)
    assert md.splitlines()[0] == "| 合并 |  | 尾列 |"
    assert "重复碎片" not in md


def test_table_grid_returns_none_without_visible_text():
    table = Table(
        rows=2,
        cols=2,
        cells=(Cell("", 0, 0), Cell("   ", 1, 1)),
        provenance=_prov(),
    )
    assert table_grid(table) is None
    assert render_table(table) == ""


# ---------------------------------------------------------------------------
# 组装：无框表重建、合并跨度、表格配对与题注归属


def _grid_region() -> Region:
    lines = (
        _line("指标", 60, 104, 100, 114),
        _line("数值", 300, 104, 340, 114),
        _line("准确率", 60, 124, 100, 134),
        _line("0.98", 300, 124, 330, 134),
        _line("召回率", 60, 144, 100, 154),
        _line("0.99", 300, 144, 330, 154),
    )
    return _region(RegionType.TABLE, None, box=Box(50, 100, 550, 200), lines=lines)


def test_table_from_region_lines_rebuilds_borderless_grid():
    region = _grid_region()
    region = Region(
        type=region.type,
        box=region.box,
        evidence=region.evidence,
        confidence=region.confidence,
        lines=region.lines
        + (
            _line(
                "注：整行说明按跨列单元格放在首列，指标口径见附录 A 与附录 B 的说明文字",
                60,
                170,
                520,
                180,
            ),
        ),
    )

    table = table_from_region_lines(region, page_index=1)

    assert table is not None
    assert (table.rows, table.cols, table.header_rows) == (4, 2, 0)
    assert table.provenance.page == 1
    mapped = {(cell.row, cell.col): cell for cell in table.cells}
    assert mapped[(0, 0)].text == "指标" and mapped[(0, 1)].text == "数值"
    assert mapped[(1, 0)].text == "准确率" and mapped[(1, 1)].text == "0.98"
    assert mapped[(2, 0)].text == "召回率" and mapped[(2, 1)].text == "0.99"
    spanning = mapped[(3, 0)]
    assert spanning.text.startswith("注：") and (spanning.row_span, spanning.col_span) == (1, 2)


def test_table_from_region_lines_merges_wrapped_rows_and_keeps_column_slot():
    """表体长文本宽于表头时仍归同一列，下一视觉行的续行并回该单元格。"""
    region = _region(
        RegionType.TABLE,
        None,
        box=Box(50, 100, 550, 200),
        lines=(
            _line("分类", 60, 100, 100, 110),
            _line("说明", 320, 100, 360, 110),
            _line("第一组", 60, 120, 120, 130),
            _line("P01", 60, 140, 110, 150),
            _line("这是一段超过十八个字符的较长说明文字", 320, 140, 540, 150),
            _line("连续文字补充", 320, 152, 440, 162),
            _line("P02", 60, 174, 110, 184),
            _line("短", 320, 174, 350, 184),
        ),
    )

    table = table_from_region_lines(region, page_index=2)

    assert table is not None
    assert (table.rows, table.cols) == (4, 2)
    mapped = {(cell.row, cell.col): cell for cell in table.cells}
    assert mapped[(0, 1)].text == "说明"
    assert mapped[(1, 0)].text == "第一组"
    assert mapped[(2, 1)].text == "这是一段超过十八个字符的较长说明文字 连续文字补充"
    assert mapped[(3, 1)].text == "短"


def test_table_from_region_lines_rejects_single_column_or_tiny_regions():
    key_value = _region(
        RegionType.TABLE,
        None,
        box=Box(50, 100, 550, 140),
        lines=(
            _line("姓名：张三", 60, 104, 160, 114),
            _line("部门：研发部", 60, 124, 170, 134),
            _line("工号：001", 60, 134, 150, 144),
        ),
    )
    assert table_from_region_lines(key_value, 0) is None

    tiny = _region(
        RegionType.TABLE,
        None,
        box=Box(50, 100, 550, 120),
        lines=(_line("A", 60, 104, 80, 114), _line("B", 100, 104, 120, 114)),
    )
    assert table_from_region_lines(tiny, 0) is None


class _FakeRawRow:
    def __init__(self, cells: list[Box | None]) -> None:
        self.cells = cells


class _FakeRawTable:
    def __init__(
        self,
        extracted: list[list[str | None]],
        boxes: list[list[Box | None]],
        header_rows: int = 0,
    ) -> None:
        self._extracted = extracted
        self.rows = [_FakeRawRow(row) for row in boxes]
        self.header_rows = header_rows

    def extract(self) -> list[list[str | None]]:
        return self._extracted


def test_table_from_raw_marks_merged_span_and_header_rows():
    shared = Box(0, 0, 40, 10)
    right = Box(40, 0, 80, 10)
    below = Box(40, 10, 80, 20)
    raw = _FakeRawTable(
        extracted=[["A", None, "B"], [None, None, "C"]],
        boxes=[[shared, shared, right], [shared, shared, below]],
        header_rows=1,
    )

    table = _table_from_raw(raw, Box(0, 0, 80, 20), Evidence.EMBEDDED, 0.95)

    assert table is not None
    assert (table.rows, table.cols, table.header_rows) == (2, 3, 1)
    mapped = {(cell.row, cell.col): cell for cell in table.cells}
    assert set(mapped) == {(0, 0), (0, 2), (1, 2)}
    merged = mapped[(0, 0)]
    assert (merged.text, merged.row_span, merged.col_span, merged.is_header) == ("A", 2, 2, True)
    assert mapped[(1, 2)].is_header is False
    assert _table_from_raw(_FakeRawTable([], []), Box(0, 0, 1, 1), Evidence.RULE, 0.5) is None


class _FakeRawHeader:
    def __init__(self, *, external: bool) -> None:
        self.external = external


def test_table_from_raw_reads_pymupdf_header_and_none_continuation_cells():
    """PyMuPDF 1.28：无 header_rows 字段；合并续格 bbox 为 None。"""
    top = Box(0, 0, 80, 10)
    raw = _FakeRawTable(
        extracted=[["编号", "内容", "备注"], ["1", "同一格", None], [None, "下一行", "末列"]],
        boxes=[
            [top, top, top],
            [top, Box(0, 10, 40, 20), None],
            [None, Box(0, 20, 40, 30), Box(40, 20, 80, 30)],
        ],
    )
    raw.header = _FakeRawHeader(external=False)
    table = _table_from_raw(raw, Box(0, 0, 80, 30), Evidence.EMBEDDED, 0.95)
    assert table is not None
    assert table.header_rows == 1
    assert table.rows == 3 and table.cols == 3
    mapped = {(cell.row, cell.col): cell for cell in table.cells}
    assert mapped[(0, 0)].row_span == 1 and mapped[(0, 0)].col_span == 1
    assert mapped[(1, 1)].col_span == 2
    assert mapped[(1, 0)].row_span == 2
    assert mapped[(2, 1)].text == "下一行" and mapped[(2, 2)].text == "末列"
    assert mapped[(0, 0)].is_header is True
    assert mapped[(1, 1)].is_header is False

    external = _FakeRawTable(
        extracted=[["列一", "列二"], ["a", "b"]],
        boxes=[[top, top], [box := Box(0, 10, 40, 20), box]],
    )
    external.header = _FakeRawHeader(external=True)
    parsed = _table_from_raw(external, Box(0, 0, 80, 20), Evidence.EMBEDDED, 0.95)
    assert parsed is not None and parsed.header_rows == 0


def test_table_from_raw_splits_packed_multiline_body_rows():
    """三线表只有表头横线时 PyMuPDF 把表体压成一行，应按等行数换行拆回多行。"""
    top = Box(0, 0, 90, 10)
    body = [Box(0, 10, 30, 40), Box(30, 10, 60, 40), Box(60, 10, 90, 40)]
    raw = _FakeRawTable(
        extracted=[
            ["产品", "单位", "产量"],
            ["原煤\n原油\n天然气", "亿吨\n万吨\n亿立方米", "48.5\n21608.7\n2620.6"],
        ],
        boxes=[[top, top, top], body],
        header_rows=1,
    )
    table = _table_from_raw(raw, Box(0, 0, 90, 40), Evidence.RULE, 0.95)
    assert table is not None
    assert (table.rows, table.cols, table.header_rows) == (4, 3, 1)
    mapped = {(cell.row, cell.col): cell for cell in table.cells}
    assert len(mapped) == 12
    assert mapped[(0, 0)].text == "产品" and mapped[(0, 0)].is_header is True
    assert mapped[(1, 0)].text == "原煤" and mapped[(3, 2)].text == "2620.6"
    assert mapped[(3, 2)].is_header is False
    assert all(cell.row_span == 1 and cell.col_span == 1 for cell in table.cells)

    unequal = _FakeRawTable(
        extracted=[["A", "B"], ["x\ny", "1\n2\n3"]],
        boxes=[[top, top], [Box(0, 10, 45, 30), Box(45, 10, 90, 30)]],
        header_rows=1,
    )
    parsed = _table_from_raw(unequal, Box(0, 0, 90, 30), Evidence.RULE, 0.95)
    assert parsed is not None and parsed.rows == 2
    assert {(cell.row, cell.col): cell.text for cell in parsed.cells}[(1, 0)] == "x\ny"


def test_fill_tables_prefers_iou_match_and_falls_back_to_region_lines():
    region = _grid_region()
    far_raw = _FakeRawTable(
        extracted=[["远表一", "远表二"], ["1", "2"]],
        boxes=[[Box(50, 150, 90, 160), Box(300, 150, 340, 160)]] * 2,
    )
    # 大框与区域 IoU = 0.31 < 0.5：旧口径「交集/较小框」会误选它，IoU 口径应退回源行重建。
    filled = _fill_tables([region], [(Box(50, 150, 550, 260), far_raw)], page_index=3)
    block = filled[0].block
    assert isinstance(block, Table)
    texts = {cell.text for cell in block.cells}
    assert "指标" in texts and "0.98" in texts and "远表一" not in texts
    assert block.provenance.page == 3

    exact_raw = _FakeRawTable(
        extracted=[["表头一", "表头二"], ["甲", "乙"]],
        boxes=[[Box(50, 100, 90, 110), Box(300, 100, 340, 110)]] * 2,
    )
    exact = _fill_tables([region], [(region.box, exact_raw)], page_index=0)
    chosen = exact[0].block
    assert isinstance(chosen, Table)
    assert {cell.text for cell in chosen.cells} == {"表头一", "表头二", "甲", "乙"}

    # 同一张 find_tables 结果不会被第二个重叠区域重复消费，第二个区域退回源行重建。
    second = _grid_region()
    both = _fill_tables([region, second], [(region.box, exact_raw)], page_index=0)
    first_block, second_block = both[0].block, both[1].block
    assert isinstance(first_block, Table) and isinstance(second_block, Table)
    assert {cell.text for cell in first_block.cells} == {"表头一", "表头二", "甲", "乙"}
    assert "指标" in {cell.text for cell in second_block.cells}


def test_attach_captions_binds_nearby_figure_and_keeps_orphan():
    figure_region = _region(
        RegionType.FIGURE,
        Figure(
            image_ref="data:image/png;base64,AAAA", provenance=_prov(box=Box(100, 100, 300, 200))
        ),
        box=Box(100, 100, 300, 200),
    )
    near_caption = _region(
        RegionType.CAPTION,
        None,
        box=Box(100, 205, 300, 220),
        lines=(_line("图 1 结果", 100, 205, 180, 220),),
    )
    far_caption = _region(
        RegionType.CAPTION,
        None,
        box=Box(100, 600, 300, 615),
        lines=(_line("孤立说明", 100, 600, 180, 615),),
    )

    result = _attach_captions([figure_region, near_caption, far_caption], 0, Source.TEXT_LAYER)

    assert len(result) == 2
    figure = result[0].block
    assert isinstance(figure, Figure) and figure.caption is not None
    assert figure.caption.text == "图 1 结果" and figure.caption.above is False
    orphan = result[1].block
    assert isinstance(orphan, Paragraph) and orphan.role is ParagraphRole.CAPTION
    assert orphan.text == "孤立说明"


# ---------------------------------------------------------------------------
# 转换器接入：model 引擎端到端、无文本层兜底与配置装配


def _context(
    source: Path, target: Path, source_format: str, target_format: str
) -> ConversionContext:
    return ConversionContext(
        ConversionKey(FileFormat(source_format), FileFormat(target_format)), source, target
    )


def _text_pdf(path: Path) -> None:
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((160, 90), "REPORT TITLE", fontsize=20, fontname="hebo")
    y = 140.0
    for index in range(6):
        page.insert_text(
            (72, y),
            f"Body paragraph line number {index} with some words.",
            fontsize=10,
            fontname="helv",
        )
        y += 16
    page.insert_text((72, y + 30), "1. Section Heading", fontsize=14, fontname="hebo")
    body_y = y + 60
    for index in range(4):
        page.insert_text(
            (72, body_y), f"More body text line {index}.", fontsize=10, fontname="helv"
        )
        body_y += 16
    document.save(path)
    document.close()


def _no_text_pdf(path: Path) -> None:
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.draw_rect(pymupdf.Rect(72, 72, 300, 200), color=(0.2, 0.2, 0.2), fill=(0.9, 0.9, 0.9))
    document.save(path)
    document.close()


def test_model_engine_end_to_end_markdown_and_html(tmp_path):
    pdf = tmp_path / "doc.pdf"
    _text_pdf(pdf)

    md_target = tmp_path / "out.md"
    PdfToMarkdownConverter(engine="model").convert(_context(pdf, md_target, "pdf", "md"))
    md = md_target.read_text(encoding="utf-8")
    assert "# REPORT TITLE" in md
    assert "Body paragraph line number 0 with some words." in md

    html_target = tmp_path / "out.html"
    PdfToHtmlConverter("semantic", "model").convert(_context(pdf, html_target, "pdf", "html"))
    html = html_target.read_text(encoding="utf-8")
    assert '<section class="page" data-page="1">' in html
    assert "<h1>REPORT TITLE</h1>" in html
    assert "Body paragraph line number 0 with some words." in html


def test_model_engine_without_text_layer_raises_or_delegates_to_fallback(tmp_path):
    pdf = tmp_path / "blank.pdf"
    _no_text_pdf(pdf)
    md_target = tmp_path / "out.md"

    with pytest.raises(ConversionError, match="没有文本层"):
        PdfToMarkdownConverter(engine="model").convert(_context(pdf, md_target, "pdf", "md"))
    with pytest.raises(ConversionError, match="没有文本层"):
        PdfToHtmlConverter("semantic", "model").convert(
            _context(pdf, tmp_path / "out.html", "pdf", "html")
        )

    class _Fallback:
        called = False

        def convert(self, context: ConversionContext) -> None:
            self.called = True
            context.target_path.write_text("OCR 兜底文本", encoding="utf-8")

    fallback = _Fallback()
    PdfToMarkdownConverter(fallback, "model").convert(_context(pdf, md_target, "pdf", "md"))
    assert fallback.called
    assert md_target.read_text(encoding="utf-8") == "OCR 兜底文本"


def test_pdf_markup_engine_setting_validates_and_reads_env(monkeypatch, tmp_path):
    assert Settings(Path("s"), Path("w")).pdf_markup_engine == "model"
    assert (
        Settings(Path("s"), Path("w"), pdf_markup_engine=" CLASSIC ").pdf_markup_engine == "classic"
    )
    with pytest.raises(ValueError, match="pdf_markup_engine"):
        Settings(Path("s"), Path("w"), pdf_markup_engine="markdown")

    monkeypatch.delenv("CONVERT_PDF_MARKUP_ENGINE", raising=False)
    monkeypatch.setenv("CONVERT_STORAGE_DIR", str(tmp_path / "storage"))
    monkeypatch.setenv("CONVERT_WEB_DIR", str(tmp_path / "web"))
    assert Settings.from_env().pdf_markup_engine == "model"
    monkeypatch.setenv("CONVERT_PDF_MARKUP_ENGINE", "classic")
    assert Settings.from_env().pdf_markup_engine == "classic"


class _StubOcr:
    def __init__(self, pages: list[list[str]]) -> None:
        self._pages = pages

    def recognize(self, document: object) -> tuple[object, ...]:
        from convert_tool.domain.value_objects import OcrLine, OcrPage

        return tuple(
            OcrPage(
                page=index,
                lines=tuple(lines),
                boxes=tuple(OcrLine(text, confidence=1.0) for text in lines),
            )
            for index, lines in enumerate(self._pages, start=1)
        )


def test_ocr_html_fallback_writes_one_section_per_page(tmp_path):
    from convert_tool.infrastructure.converters.scanned_pdf import OcrHtmlFallback
    from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage

    source = tmp_path / "scan.pdf"
    _no_text_pdf(source)
    target = tmp_path / "out.html"
    engine = _StubOcr([["第一行 <b>", "第二行"], ["第二页 & 内容"]])

    OcrHtmlFallback(engine, LocalFileStorage(tmp_path)).convert(  # type: ignore[arg-type]
        _context(source, target, "pdf", "html")
    )

    html = target.read_text(encoding="utf-8")
    assert "<title>scan</title>" in html
    assert '<section class="page" data-page="1">' in html
    assert "<p>第一行 &lt;b&gt;</p>" in html and "<p>第二行</p>" in html
    assert '<section class="page" data-page="2">' in html
    assert "<p>第二页 &amp; 内容</p>" in html


def test_ocr_html_fallback_with_no_text_reports_clear_error(tmp_path):
    from convert_tool.infrastructure.converters.scanned_pdf import OcrHtmlFallback
    from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage

    source = tmp_path / "scan.pdf"
    _no_text_pdf(source)
    fallback = OcrHtmlFallback(
        _StubOcr([[]]),  # type: ignore[arg-type]
        LocalFileStorage(tmp_path),
    )
    with pytest.raises(ConversionError, match="OCR 未识别出任何文本"):
        fallback.convert(_context(source, tmp_path / "out.html", "pdf", "html"))


def test_semantic_html_without_text_layer_delegates_to_scanned_fallback(tmp_path):
    pdf = tmp_path / "blank.pdf"
    _no_text_pdf(pdf)

    class _Fallback:
        def __init__(self) -> None:
            self.calls = 0

        def convert(self, context: ConversionContext) -> None:
            self.calls += 1
            context.target_path.write_text("<p>OCR 兜底</p>", encoding="utf-8")

    for engine in ("classic", "model"):
        fallback = _Fallback()
        target = tmp_path / f"out_{engine}.html"
        PdfToHtmlConverter("semantic", engine, fallback).convert(
            _context(pdf, target, "pdf", "html")
        )
        assert fallback.calls == 1
        assert target.read_text(encoding="utf-8") == "<p>OCR 兜底</p>"


def test_factory_wires_pdf_markup_engine_into_markdown_and_html():
    md_key = ConversionKey(FileFormat("pdf"), FileFormat("md"))
    html_key = ConversionKey(FileFormat("pdf"), FileFormat("html"))

    def inner(converter: object) -> Any:
        # 注册表返回的是带来源检查的外层包装，真正的转换器在 `_inner`。
        return getattr(converter, "_inner", converter)

    default = build_converter_registry()
    assert inner(default.resolve(md_key))._engine == "model"
    assert inner(default.resolve(html_key))._engine == "model"

    # 默认 model（语义文档模型渲染）；显式 classic（如 CONVERT_PDF_MARKUP_ENGINE=classic）时两条链路一起切回旧实现。
    classic = build_converter_registry(options=ConverterOptions(pdf_markup_engine="classic"))
    markdown = inner(classic.resolve(md_key))
    html = inner(classic.resolve(html_key))
    assert isinstance(markdown, PdfToMarkdownConverter) and markdown._engine == "classic"
    assert isinstance(html, PdfToHtmlConverter) and html._engine == "classic"

    fallback_sentinel = object()
    with_fallback = build_converter_registry(scanned_html_fallback=fallback_sentinel)  # type: ignore[arg-type]
    assert inner(with_fallback.resolve(html_key))._scanned_fallback is fallback_sentinel


def test_ocr_page_tables_use_ocr_region_text_instead_of_garbled_text_layer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OCR 页的表格文字取自版面 OCR 行，而不是可能乱码的 PyMuPDF 文本层。"""
    from convert_tool.infrastructure.document_ir import assemble as assemble_module
    from convert_tool.infrastructure.document_ir.model import Page, PageKind

    pdf = tmp_path / "garbled.pdf"
    document = pymupdf.open()
    page = document.new_page(width=600, height=300)
    for row in range(2):
        for col in range(2):
            rect = pymupdf.Rect(50 + col * 250, 100 + row * 40, 300 + col * 250, 140 + row * 40)
            page.draw_rect(rect, color=(0, 0, 0), width=1)
            page.insert_text((rect.x0 + 6, rect.y0 + 24), f"GARBLED{row}{col}", fontsize=12)
    document.save(pdf)
    document.close()
    layout = DocumentModel(
        pages=(
            Page(
                0,
                600,
                300,
                (
                    _region(
                        RegionType.TABLE,
                        None,
                        box=Box(50, 100, 550, 200),
                        lines=_grid_region().lines,
                    ),
                ),
                kind=PageKind.BODY,
            ),
        )
    )
    monkeypatch.setattr(assemble_module, "build_document_layout", lambda *a, **k: layout)
    model = assemble_module.assemble_document_model(
        pdf, ocr_pages={0: object()}, include_images=False
    )
    table = next(block for block in model.iter_blocks() if isinstance(block, Table))
    texts = {cell.text for cell in table.cells}
    assert {"指标", "数值", "准确率", "0.98", "召回率", "0.99"} <= texts
    assert not any("GARBLED" in text for text in texts)
