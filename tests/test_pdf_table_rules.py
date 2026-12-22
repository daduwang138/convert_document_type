"""PDF 框线样式与逻辑行保真回归。

覆盖两条 PDF→Word 路线共用的根因：
1. 坐标/表单引擎按源矢量线型写 ``dotted`` / ``dashed``，并把无框线的连续
   文本行合并成一个逻辑单元格（不再一行一个 Word 表格行）；
2. 流式 pdf2docx 引擎通过 ``table_rules`` 后处理按源框线恢复边框显隐与线型。
"""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from convert_tool.domain.value_objects import ConversionKey, FileFormat, LayoutMode
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.factory import build_converter_registry

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
KEY = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
SAMPLE = Path("tests/测试文件/2027年军队文职人员公开招考准考证.pdf")


def _convert(source: Path, target: Path, layout: LayoutMode = LayoutMode.FLOW) -> Path:
    build_converter_registry().resolve(KEY).convert(
        ConversionContext(KEY, source, target, layout=layout)
    )
    return target


def _make_dotted_table_pdf(
    path: Path, *, invoice_hint: bool, invisible_shapes: bool = False
) -> None:
    """合成一个带外框和分段线的点线表格；正文区无内部横线。"""
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    for x in (50, 550):
        page.draw_line((x, 80), (x, 700), color=(0, 0, 0), width=0.5, dashes="[1 1] 0")
    for y in (80, 120, 200, 700):
        page.draw_line((50, y), (550, y), color=(0, 0, 0), width=0.5, dashes="[1 1] 0")
    # 白底矩形不是框线，不得把虚线样式冲掉。
    page.draw_rect(pymupdf.Rect(50, 80, 550, 700), color=None, fill=(1, 1, 1))
    if invisible_shapes:
        # 不可见路径（透明度为 0）不是框线，不得切出额外行或边框。
        page.draw_line((50, 275), (550, 275), color=(0, 0, 0), width=0.5, stroke_opacity=0)
        page.draw_rect(pymupdf.Rect(50, 320, 550, 322), color=None, fill=(0, 0, 0), fill_opacity=0)
    title = "增值税发票" if invoice_hint else "标题"
    page.insert_text((80, 105), title, fontsize=12, fontname="china-s")
    page.insert_text((80, 165), "表头", fontsize=10, fontname="china-s")
    for index, y in enumerate((250, 300, 350), start=1):
        page.insert_text((80, y), f"第{index}行注意事项文本", fontsize=10, fontname="china-s")
    document.save(str(path))
    document.close()


def _row_border_vals(tr) -> list[str]:
    from docx.oxml.ns import qn

    values: list[str] = []
    for tc in tr.findall(f"{W}tc"):
        borders = tc.find(f"{W}tcPr/{W}tcBorders")
        if borders is None:
            continue
        for edge in borders:
            if edge.tag.rsplit("}", 1)[-1] in {"top", "left", "bottom", "right", "start", "end"}:
                values.append(edge.get(qn("w:val")) or "")
    return values


def _paragraph_count(tc) -> int:
    return len(tc.findall(f"{W}p"))


def test_dash_style_maps_pdf_dash_pattern_to_word_border():
    from convert_tool.infrastructure.converters.form_layout_geometry import _dash_style

    assert _dash_style(None) == "single"
    assert _dash_style("[] 0") == "single"
    assert _dash_style("[ 1 1 ] 0") == "dotted"
    assert _dash_style("[ 0 2.25 ] 0") == "dotted"
    assert _dash_style("[ 0.5 3 ] 0") == "dotted"
    assert _dash_style("[ 2.5 2.5 ] 0") == "dashed"
    assert _dash_style("[ 4 2 ] 0") == "dashed"


def test_form_engine_keeps_dotted_borders_and_merges_notes_lines(tmp_path):
    """表单引擎：点线不变成实线；无框线的多行正文合成一个逻辑单元格。"""
    from docx import Document

    source = tmp_path / "form.pdf"
    _make_dotted_table_pdf(source, invoice_hint=True)
    target = _convert(source, tmp_path / "form.docx")

    table = Document(str(target)).tables[0]
    rows = table._tbl.findall(f"{W}tr")
    assert len(rows) == 3
    assert _paragraph_count(rows[2].findall(f"{W}tc")[0]) == 3
    values = {value for row in rows for value in _row_border_vals(row)}
    assert values == {"dotted"}, f"源框线为点线，输出不应出现其他线型：{values}"


def test_pdf2docx_engine_table_rules_restores_source_dotted_borders(tmp_path):
    """pdf2docx 路线：后处理按源 PDF 框线把实线改回点线，并保留正文段落。"""
    from docx import Document

    source = tmp_path / "body.pdf"
    _make_dotted_table_pdf(source, invoice_hint=False)
    target = _convert(source, tmp_path / "body.docx")

    table = Document(str(target)).tables[0]
    rows = table._tbl.findall(f"{W}tr")
    assert len(rows) == 3
    assert _paragraph_count(rows[2].findall(f"{W}tc")[0]) == 3
    values = {value for row in rows for value in _row_border_vals(row)}
    assert values == {"dotted"}


def test_table_rules_post_pass_merges_phantom_line_rows_and_restores_dotted(tmp_path):
    """后处理自身也要能合并 pdf2docx 常见的一行一表格行，并补回末行底线。"""
    from docx import Document

    from convert_tool.infrastructure.converters.fidelity.table_rules import restore_table_rules

    source = tmp_path / "rules.pdf"
    _make_dotted_table_pdf(source, invoice_hint=False)
    document = Document()
    table = document.add_table(rows=5, cols=1)
    for row, text in zip(
        table.rows,
        ["标题", "表头", "第1行注意事项文本", "第2行注意事项文本", "第3行注意事项文本"],
        strict=True,
    ):
        row.cells[0].text = text
    target = tmp_path / "input.docx"
    document.save(str(target))

    changed = restore_table_rules(target, source)

    result = Document(str(target)).tables[0]
    rows = result._tbl.findall(f"{W}tr")
    assert changed == 1
    assert len(rows) == 3
    assert _paragraph_count(rows[2].findall(f"{W}tc")[0]) == 3
    values = {value for row in rows for value in _row_border_vals(row)}
    assert values == {"dotted"}


def test_transparent_vector_shapes_do_not_create_phantom_borders(tmp_path):
    """透明描边/填充不是框线：两条引擎都不得因此多出行或坏掉点线样式。"""
    from docx import Document

    for invoice_hint, name in ((True, "form"), (False, "body")):
        source = tmp_path / f"{name}.pdf"
        _make_dotted_table_pdf(source, invoice_hint=invoice_hint, invisible_shapes=True)
        target = _convert(source, tmp_path / f"{name}.docx")

        table = Document(str(target)).tables[0]
        rows = table._tbl.findall(f"{W}tr")
        assert len(rows) == 3, f"{name} 模式被透明路径切出多余行：{len(rows)}"
        assert _paragraph_count(rows[2].findall(f"{W}tc")[0]) == 3
        values = {value for row in rows for value in _row_border_vals(row)}
        assert values == {"dotted"}, f"{name} 模式出现非源框线：{values}"


@pytest.mark.skipif(not SAMPLE.is_file(), reason="缺少准考证样本")
def test_admission_ticket_notes_area_has_no_extra_lines_and_dotted_border(tmp_path):
    """真实样本：注意事项正文无内部横线，Word 合成一行；所有框线仍是点线。"""
    from docx import Document

    target = _convert(SAMPLE, tmp_path / "ticket.docx")
    document = Document(str(target))
    table = document.tables[0]
    rows = table._tbl.findall(f"{W}tr")
    assert len(rows) <= 16, f"空框线文本行仍被拆成过多表格行：{len(rows)}"

    texts = ["".join((t.text or "") for t in row.iter(f"{W}t")).replace(" ", "") for row in rows]
    notes_index = next(index for index, text in enumerate(texts) if "注意事项" in text)
    notes_row = rows[notes_index + 1]
    assert _paragraph_count(notes_row.findall(f"{W}tc")[0]) >= 20

    hint_index = next(index for index, text in enumerate(texts) if "部分规定提示" in text)
    hint_row = rows[hint_index + 1]
    assert _paragraph_count(hint_row.findall(f"{W}tc")[0]) >= 8

    values = {value for row in rows for value in _row_border_vals(row)}
    assert values == {"dotted"}, f"样本全部框线应为 0.5pt 点线，实际出现：{values}"
    all_text = "".join(t.text or "" for t in document.element.body.iter(f"{W}t"))
    assert "严禁修改准考证内容" in all_text
    assert "最高人民法院" in all_text
