"""MFQ 测试设计用例：PDF→Word 框线与表格保真。

设计节点见 ``docs/TEST_DESIGN.md`` §2.4 / §3 / §4：
- MD-14 框线可见性与填充判定
- MD-15 PDF dash 线型映射到 Word 边框
- MD-16 流式 table_rules 四边显隐、线型与表级边框清理
- MD-17 固定版式矢量框线背景保真
- MD-18 含空表行/纵向合并表的保守跳过边界
- FI-09 多表连续匹配的源行游标隔离
- QC-07 框线后处理幂等性
"""

from __future__ import annotations

from pathlib import Path

import pymupdf

from convert_tool.domain.value_objects import ConversionKey, FileFormat, LayoutMode
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.factory import build_converter_registry

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
KEY = ConversionKey(FileFormat("pdf"), FileFormat("docx"))


def _convert(source: Path, target: Path, layout: LayoutMode = LayoutMode.FLOW) -> Path:
    build_converter_registry().resolve(KEY).convert(
        ConversionContext(KEY, source, target, layout=layout)
    )
    return target


def _make_border_table_pdf(
    path: Path,
    *,
    invoice_hint: bool = False,
    dash: str = "[1 1] 0",
    color: tuple[float, float, float] = (0, 0, 0),
    width: float = 0.5,
) -> None:
    """合成点线/虚线表格：三行正文，末段三行之间无横线。"""
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    for x in (50, 550):
        page.draw_line((x, 80), (x, 700), color=color, width=width, dashes=dash)
    for y in (80, 120, 200, 700):
        page.draw_line((50, y), (550, y), color=color, width=width, dashes=dash)
    page.draw_rect(pymupdf.Rect(50, 80, 550, 700), color=None, fill=(1, 1, 1))
    title = "增值税发票" if invoice_hint else "标题"
    page.insert_text((80, 105), title, fontsize=12, fontname="china-s")
    page.insert_text((80, 165), "表头", fontsize=10, fontname="china-s")
    for index, y in enumerate((250, 300, 350), start=1):
        page.insert_text((80, y), f"第{index}行注意事项文本", fontsize=10, fontname="china-s")
    document.save(str(path))
    document.close()


def _border_specs(table) -> list[tuple[str, str, str, str]]:
    from docx.oxml.ns import qn

    specs: list[tuple[str, str, str, str]] = []
    for tr in table._tbl.findall(f"{W}tr"):
        for tc in tr.findall(f"{W}tc"):
            borders = tc.find(f"{W}tcPr/{W}tcBorders")
            if borders is None:
                continue
            for edge in borders:
                local = edge.tag.rsplit("}", 1)[-1]
                if local not in {"top", "left", "bottom", "right", "start", "end"}:
                    continue
                specs.append(
                    (
                        local,
                        edge.get(qn("w:val")) or "",
                        edge.get(qn("w:sz")) or "",
                        edge.get(qn("w:color")) or "",
                    )
                )
    return specs


def _row_border_vals(tr) -> list[str]:
    from docx.oxml.ns import qn

    values: list[str] = []
    for tc in tr.findall(f"{W}tc"):
        borders = tc.find(f"{W}tcPr/{W}tcBorders")
        if borders is None:
            continue
        for edge in borders:
            if edge.tag.rsplit("}", 1)[-1] in {
                "top",
                "left",
                "bottom",
                "right",
                "start",
                "end",
            }:
                values.append(edge.get(qn("w:val")) or "")
    return values


def _paragraph_count(tc) -> int:
    return len(tc.findall(f"{W}p"))


def test_md14_transparent_shapes_ignored_and_dark_fill_line_kept():
    """MD-14：透明描边/填充不是框线；不透明深色细填充矩形可当实线。"""
    from convert_tool.infrastructure.converters.form_layout_geometry import _collect_rules

    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.draw_line((50, 80), (50, 200), color=(0, 0, 0), width=0.5, dashes="[1 1] 0")
    page.draw_line((550, 80), (550, 200), color=(0, 0, 0), width=0.5, dashes="[1 1] 0")
    page.draw_line((50, 80), (550, 80), color=(0, 0, 0), width=0.5, dashes="[1 1] 0")
    page.draw_line((50, 200), (550, 200), color=(0, 0, 0), width=0.5, dashes="[1 1] 0")
    # 不可见路径：不得被采集
    page.draw_line((50, 120), (550, 120), color=(0, 0, 0), width=0.5, stroke_opacity=0)
    page.draw_rect(pymupdf.Rect(50, 140, 550, 142), color=None, fill=(0, 0, 0), fill_opacity=0)
    # 可见的细深色填充矩形：部分发票用它画分隔线，应保留为 single
    page.draw_rect(pymupdf.Rect(50, 170, 550, 172), color=None, fill=(0, 0, 0))

    horizontal, vertical = _collect_rules(page)
    document.close()

    visible_ys = [round(rule.pos, 1) for rule in horizontal]
    assert 80.0 in visible_ys
    assert 200.0 in visible_ys
    assert not any(abs(y - 120) < 1.5 for y in visible_ys)
    assert not any(abs(y - 141) < 1.5 for y in visible_ys)
    dark_fill = [rule for rule in horizontal if abs(rule.pos - 171) < 0.2]
    assert len(dark_fill) == 1
    assert dark_fill[0].style == "single"
    assert dark_fill[0].width == 2
    assert all(rule.style == "dotted" for rule in horizontal if abs(rule.pos - 171) >= 0.2)
    assert all(rule.style == "dotted" for rule in vertical)


def test_md15_wide_gap_dotted_with_color_width_survives_both_routes(tmp_path):
    """MD-15：黑红宽间距点线经表单引擎和 pdf2docx+table_rules 都保留样式/颜色/线宽。"""
    from docx import Document

    for invoice_hint, name in ((True, "form"), (False, "body")):
        source = tmp_path / f"{name}.pdf"
        target = tmp_path / f"{name}.docx"
        _make_border_table_pdf(
            source,
            invoice_hint=invoice_hint,
            dash="[0 2.25] 0",
            color=(0.5, 0, 0),
            width=1.0,
        )
        _convert(source, target)

        table = Document(str(target)).tables[0]
        rows = table._tbl.findall(f"{W}tr")
        assert len(rows) == 3, f"{name}: 注意事项正文应合并为一行"
        assert _paragraph_count(rows[2].findall(f"{W}tc")[0]) == 3
        specs = _border_specs(table)
        assert specs, f"{name}: 源框线未写入单元格边框"
        assert {style for _, style, _, _ in specs} == {"dotted"}, name
        assert {size for _, _, size, _ in specs} == {"8"}, name
        assert {color for _, _, _, color in specs} == {"800000"}, name


def test_md16_table_rules_restores_edges_and_open_bottom_as_nil(tmp_path):
    """MD-16：按源 PDF 还原四边；源页不存在的底边必须写 nil，表级边框清空。"""
    from docx import Document
    from docx.oxml.ns import qn

    from convert_tool.infrastructure.converters.fidelity.table_rules import restore_table_rules

    source = tmp_path / "open_bottom.pdf"
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.draw_line((50, 80), (50, 220), color=(0, 0, 0), width=0.5, dashes="[1 1] 0")
    page.draw_line((550, 80), (550, 220), color=(0, 0, 0), width=0.5, dashes="[1 1] 0")
    page.draw_line((50, 80), (550, 80), color=(0, 0, 0), width=1.0, dashes="[4 2] 0")
    page.draw_line((50, 140), (550, 140), color=(0, 0, 0), width=1.0, dashes="[4 2] 0")
    page.insert_text((80, 105), "第一行", fontsize=10, fontname="china-s")
    page.insert_text((80, 175), "第二行", fontsize=10, fontname="china-s")
    document.save(str(source))
    document.close()

    target = tmp_path / "input.docx"
    docx = Document()
    table = docx.add_table(rows=2, cols=1)
    table.style = "Table Grid"
    for row, text in zip(table.rows, ["第一行", "第二行"], strict=True):
        row.cells[0].text = text
    docx.save(str(target))

    assert restore_table_rules(target, source) == 1

    result = Document(str(target)).tables[0]
    rows = result._tbl.findall(f"{W}tr")
    tbl_borders = result._tbl.find(f"{W}tblPr/{W}tblBorders")
    assert tbl_borders is not None
    assert {edge.get(qn("w:val")) for edge in tbl_borders} == {"none"}

    def edge(tr, name: str) -> tuple[str, str]:
        tc = tr.findall(f"{W}tc")[0]
        node = tc.find(f"{W}tcPr/{W}tcBorders/{W}{name}")
        assert node is not None, f"缺少 {name} 边框节点"
        return node.get(qn("w:val")) or "", node.get(qn("w:sz")) or ""

    assert edge(rows[0], "top")[0] == "dashed"
    assert edge(rows[0], "bottom")[0] == "dashed"
    assert edge(rows[1], "top")[0] == "dashed"
    assert edge(rows[1], "bottom")[0] == "nil"
    assert edge(rows[0], "left")[0] == "dotted"
    assert edge(rows[0], "right")[0] == "dotted"
    assert edge(rows[0], "top")[1] == "8"


def test_md17_fixed_layout_keeps_vector_borders_as_background(tmp_path):
    """MD-17：固定版式把矢量框线落成背景图，不走 table_rules 的表格边框归一。"""
    import zipfile

    from docx import Document

    source = tmp_path / "fixed.pdf"
    target = tmp_path / "fixed.docx"
    _make_border_table_pdf(source, invoice_hint=False, dash="[1 1] 0")
    _convert(source, target, LayoutMode.FIXED)

    output = Document(str(target))
    assert len(output.tables) == 0
    with zipfile.ZipFile(target) as archive:
        media = [name for name in archive.namelist() if name.startswith("word/media/")]
    assert media, "固定版式应把源 PDF 矢量框线落成页面背景图"


def test_md18_blank_row_table_is_conservatively_skipped(tmp_path):
    """MD-18：表内出现完全空行时 table_rules 保守跳过，不冒险错配行几何。"""
    from docx import Document

    from convert_tool.infrastructure.converters.fidelity.table_rules import restore_table_rules

    source = tmp_path / "blank_row.pdf"
    _make_border_table_pdf(source, invoice_hint=False)

    target = tmp_path / "blank_row.docx"
    docx = Document()
    table = docx.add_table(rows=4, cols=1)
    table.style = "Table Grid"
    for row, text in zip(
        table.rows,
        ["标题", "表头", "", "第1行注意事项文本"],
        strict=True,
    ):
        row.cells[0].text = text
    docx.save(str(target))

    assert restore_table_rules(target, source) == 0
    result = Document(str(target))
    assert len(result.tables[0].rows) == 4
    assert result.tables[0].style.name == "Table Grid"


def test_fi09_two_tables_keep_independent_source_line_cursors(tmp_path):
    """FI-09：同文多表连续处理时，游标必须推进，后表不能错配前表框线。"""
    from docx import Document

    from convert_tool.infrastructure.converters.fidelity.table_rules import restore_table_rules

    source = tmp_path / "two_tables.pdf"
    pdf = pymupdf.open()
    page = pdf.new_page(width=595, height=842)

    def draw_block(top: int, dash: str) -> None:
        for x in (50, 550):
            page.draw_line((x, top), (x, top + 140), color=(0, 0, 0), width=0.5, dashes=dash)
        for offset in (0, 40, 80, 140):
            page.draw_line(
                (50, top + offset), (550, top + offset), color=(0, 0, 0), width=0.5, dashes=dash
            )
        for offset, text in ((25, "标题"), (65, "正文"), (105, "备注")):
            page.insert_text((80, top + offset), text, fontsize=10, fontname="china-s")

    draw_block(80, "[1 1] 0")
    draw_block(300, "[4 2] 0")
    pdf.save(str(source))
    pdf.close()

    target = tmp_path / "two_tables.docx"
    docx = Document()
    for _ in range(2):
        table = docx.add_table(rows=3, cols=1)
        table.style = "Table Grid"
        for row, text in zip(table.rows, ["标题", "正文", "备注"], strict=True):
            row.cells[0].text = text
    docx.save(str(target))

    assert restore_table_rules(target, source) == 2
    first, second = Document(str(target)).tables
    assert {value for row in first._tbl.findall(f"{W}tr") for value in _row_border_vals(row)} == {
        "dotted"
    }
    assert {value for row in second._tbl.findall(f"{W}tr") for value in _row_border_vals(row)} == {
        "dashed"
    }


def test_qc07_table_rules_second_run_is_idempotent(tmp_path):
    """QC-07：同一产物重复执行 table_rules 不应再次改行/改边框。"""
    from docx import Document

    from convert_tool.infrastructure.converters.fidelity.table_rules import restore_table_rules

    source = tmp_path / "idempotent.pdf"
    _make_border_table_pdf(source, invoice_hint=False, dash="[0 2.25] 0")

    target = tmp_path / "idempotent.docx"
    docx = Document()
    table = docx.add_table(rows=5, cols=1)
    for row, text in zip(
        table.rows,
        ["标题", "表头", "第1行注意事项文本", "第2行注意事项文本", "第3行注意事项文本"],
        strict=True,
    ):
        row.cells[0].text = text
    docx.save(str(target))

    assert restore_table_rules(target, source) == 1
    assert restore_table_rules(target, source) == 0

    result = Document(str(target)).tables[0]
    rows = result._tbl.findall(f"{W}tr")
    assert len(rows) == 3
    assert _paragraph_count(rows[2].findall(f"{W}tc")[0]) == 3
    values = {value for row in rows for value in _row_border_vals(row)}
    assert values == {"dotted"}
