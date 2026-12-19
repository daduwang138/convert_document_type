"""无框表格行列重建与 DOCX 后处理的单元测试。

覆盖三个新后处理：
1. ``pdf_table_rebuild``：按文本坐标重建无框表格行列；
2. ``restore_degenerate_tables``：把退化的 DOCX 表格行替换为重建结果；
3. ``restore_title_center``：把大字号标题从混合段落拆出并居中；
4. ``restore_image_position`` 多图：把图片集中到表格之前。
"""

from __future__ import annotations

from pathlib import Path

import pytest

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _make_degenerate_docx(path: Path, lines: list[str], column_count: int = 5) -> None:
    """生成一个含退化行（单 tc gridSpan=N + 多段多 tab）的 DOCX。"""
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    document = Document()
    table = document.add_table(rows=1, cols=column_count)
    row = table.rows[0]
    # 清掉默认 tc，只留一个横跨全行的退化 tc。
    tr = row._tr
    for tc in tr.findall(f"{W}tc"):
        tr.remove(tc)
    tc = OxmlElement("w:tc")
    tcPr = OxmlElement("w:tcPr")
    grid_span = OxmlElement("w:gridSpan")
    grid_span.set(f"{W}val", str(column_count))
    tcPr.append(grid_span)
    tc.append(tcPr)
    for line in lines:
        p = OxmlElement("w:p")
        parts = line.split("\t")
        for part_index, part in enumerate(parts):
            if part_index > 0:
                tab = OxmlElement("w:tab")
                r = OxmlElement("w:r")
                r.append(tab)
                p.append(r)
            if part:
                r = OxmlElement("w:r")
                t = OxmlElement("w:t")
                t.text = part
                t.set(qn("xml:space"), "preserve")
                r.append(t)
                p.append(r)
        tc.append(p)
    tr.append(tc)
    document.save(str(path))


def _table_matrix(docx_path: Path) -> list[list[str]]:
    """读 DOCX 第一张表为纯文本矩阵。"""
    from docx import Document

    document = Document(str(docx_path))
    matrix = []
    for row in document.tables[0].rows:
        cells = [
            "".join(t.text or "" for t in tc.iter(f"{W}t")).strip()
            for tc in row._tr.findall(f"{W}tc")
        ]
        matrix.append(cells)
    return matrix


def _physical_cells(row) -> list[str]:
    return [
        "".join(node.text or "" for node in cell.iter(f"{W}t")).strip()
        for cell in row._tr.findall(f"{W}tc")
    ]


# ---- pdf_table_rebuild 单元测试 ----


class _FakePage:
    """构造一个含水平框线和文本块的假页面，供单元测试用。"""

    def __init__(
        self,
        width: float,
        rules: list[float],
        text_lines: list[tuple[str, float, float, float, float]],
    ):
        self._rect = type("Rect", (), {"width": width})()
        self._rules = rules
        self._text = text_lines

    @property
    def rect(self):
        return self._rect

    def get_text(self, mode: str):
        blocks = []
        if mode == "dict":
            for text, x0, y0, x1, y1 in self._text:
                blocks.append(
                    {
                        "type": 0,
                        "lines": [
                            {
                                "bbox": (x0, y0, x1, y1),
                                "spans": [{"text": text}],
                            }
                        ],
                    }
                )
            return {"blocks": blocks}
        raise NotImplementedError

    def get_drawings(self):
        items = []
        for y in self._rules:
            items.append({"items": [("l", (0, y, 100, y), (self._rect.width, y))]})
        return items


def test_rebuild_band_restores_eight_column_invoice_header():
    """电子发票明细表的 8 列表头应被正确重建。"""
    from convert_tool.infrastructure.converters.pdf_table_rebuild import (
        TableBand,
        TextItem,
        rebuild_band,
    )

    header = [
        ("项目名称", 45, 151, 81, 160),
        ("规格型号", 119, 151, 155, 160),
        ("单 位", 190, 151, 217, 160),
        ("数 量", 263, 151, 290, 160),
        ("单 价", 334, 151, 361, 160),
        ("金 额", 406, 151, 433, 160),
        ("税率/征收率", 446, 151, 496, 160),
        ("税 额", 551, 151, 578, 160),
    ]
    data_row = [
        ("*体育用品*羽毛球", 12.8, 160, 84, 169),
        ("F9", 119, 161, 128, 170),
        ("打", 198, 161, 207, 170),
        ("1", 286, 161, 290, 170),
        ("100.318584070796", 297, 161, 361, 169),
        ("100.32", 406, 161, 433, 170),
        ("13%", 465, 161, 478, 170),
        ("13.04", 560, 161, 582, 170),
    ]
    items = tuple(
        TextItem(text=t, x0=x0, y0=y0, x1=x1, y1=y1) for t, x0, y0, x1, y1 in header + data_row
    )
    band = TableBand(top=147, bottom=272, items=items)
    matrix = rebuild_band(band)
    assert len(matrix) == 2
    assert matrix[0] == [
        "项目名称",
        "规格型号",
        "单 位",
        "数 量",
        "单 价",
        "金 额",
        "税率/征收率",
        "税 额",
    ]
    assert matrix[1] == [
        "*体育用品*羽毛球",
        "F9",
        "打",
        "1",
        "100.318584070796",
        "100.32",
        "13%",
        "13.04",
    ]


def test_rebuild_band_returns_empty_for_single_row():
    """只有一行文本（非表格）时返回空列表。"""
    from convert_tool.infrastructure.converters.pdf_table_rebuild import (
        TableBand,
        TextItem,
        rebuild_band,
    )

    items = (TextItem("随便一段文字", 30, 100, 200, 110),)
    band = TableBand(top=90, bottom=120, items=items)
    assert rebuild_band(band) == []


def test_detect_bands_returns_empty_without_rules():
    """没有水平框线时 detect_bands 返回空列表。"""
    from convert_tool.infrastructure.converters.pdf_table_rebuild import detect_bands

    page = _FakePage(
        width=200,
        rules=[],
        text_lines=[("内容", 10, 110, 50, 120), ("内容2", 60, 130, 100, 140)],
    )
    bands = detect_bands(page)
    assert bands == []


# ---- restore_degenerate_tables DOCX 后处理测试 ----


def test_restore_degenerate_tables_replaces_single_cell_row(tmp_path):
    """退化行（单 tc + 多 tab + 多段）应被替换为多行多列。"""

    # 构造一个极简的源 PDF 模拟对象——直接 mock detect_bands/rebuild_band。
    docx_path = tmp_path / "degenerate.docx"
    _make_degenerate_docx(
        docx_path,
        [
            "项目名称\t规格型号\t金额",
            "商品A\t型号X\t100",
        ],
    )

    # 用 monkeypatch 替换 PDF 打开和带重建。
    # 直接调用 _restore_table，绕过 PDF 读取。
    from docx import Document

    import convert_tool.infrastructure.converters.docx_layout_fidelity as mod

    document = Document(str(docx_path))
    table = document.tables[0]
    matrix = [["项目名称", "规格型号", "金额"], ["商品A", "型号X", "100"]]
    moved = mod._restore_table(table, [matrix])
    document.save(str(docx_path))
    assert moved == 1

    result = _table_matrix(docx_path)
    assert len(result) == 2
    assert result[0] == ["项目名称", "规格型号", "金额"]
    assert result[1] == ["商品A", "型号X", "100"]


def test_restore_degenerate_tables_skips_normal_table(tmp_path):
    """正常多列表格不应被修改。"""
    from docx import Document

    from convert_tool.infrastructure.converters.docx_layout_fidelity import (
        _restore_table,
    )

    path = tmp_path / "normal.docx"
    _make_table_docx(path, [["甲", "乙", "丙"], ["1", "2", "3"]])
    document = Document(str(path))
    table = document.tables[0]
    moved = _restore_table(table, [[["a", "b", "c"]]])
    assert moved == 0


def test_restore_degenerate_tables_no_cover_keeps_grid(tmp_path):
    """矩阵覆盖不足时不得扩 tblGrid / 重缩放 gridSpan。

    单列填写/叙述表可能被全局最大列数的无关带命中；若先扩网格再做覆盖校验，
    即使一行都不替换也会污染原本正常的合并结构。
    """
    from docx import Document

    from convert_tool.infrastructure.converters.docx_layout_fidelity import (
        _restore_table,
    )

    path = tmp_path / "no-cover.docx"
    _make_degenerate_docx(
        path,
        ["这是一段较长的个人情况说明文字\t附带填写项", "第二段叙述内容\t另一项"],
        column_count=1,
    )
    document = Document(str(path))
    table = document.tables[0]

    def grid_signature():
        grid_cols = [col.get(f"{W}w") for col in table._tbl.findall(f"{W}tblGrid/{W}gridCol")]
        spans = []
        for tr in table._tbl.findall(f"{W}tr"):
            for tc in tr.findall(f"{W}tc"):
                node = tc.find(f"{W}tcPr/{W}gridSpan")
                spans.append(node.get(f"{W}val") if node is not None else "1")
        return grid_cols, spans

    before = grid_signature()
    # 3 列矩阵且几乎不覆盖原行字符，覆盖度远低于 0.85。
    moved = _restore_table(table, [[["无关", "矩阵", "列"], ["x", "y", "z"]]])
    after = grid_signature()

    assert moved == 0
    assert after == before
    assert len(after[0]) == 1  # tblGrid 仍只有一列（宽度值不关心，前后相等即可）
    assert after[1] == ["1"]


# ---- 跨页重复表头 ----


def _has_repeat_header(path: Path) -> bool:
    from docx import Document

    document = Document(str(path))
    tr = document.tables[0]._tbl.findall(f"{W}tr")[0]
    return tr.find(f"{W}trPr/{W}tblHeader") is not None


def test_repeated_header_marked_for_data_grid(tmp_path):
    """短列名 + 多行同构数据的明细表应标记跨页重复表头。"""
    from docx import Document

    from convert_tool.infrastructure.converters.docx_layout_fidelity import (
        restore_repeated_table_headers,
    )

    path = tmp_path / "grid.docx"
    document = Document()
    table = document.add_table(rows=4, cols=3)
    for col, value in enumerate(["日期", "科目", "成绩"]):
        table.cell(0, col).text = value
    for row in range(1, 4):
        for col in range(3):
            table.cell(row, col).text = f"{row}-{col}"
    document.save(str(path))

    assert restore_repeated_table_headers(path) == 1
    assert _has_repeat_header(path)


def test_repeated_header_skipped_for_long_form_label(tmp_path):
    """首行是长句/说明标签的意见栏不应标记为表头。"""
    from docx import Document

    from convert_tool.infrastructure.converters.docx_layout_fidelity import (
        restore_repeated_table_headers,
    )

    path = tmp_path / "form.docx"
    document = Document()
    table = document.add_table(rows=3, cols=2)
    table.cell(0, 0).text = "系（部）审查推荐意见（包括思想政治条件、工作态度等）"
    table.cell(0, 1).text = "同意"
    for row in (1, 2):
        table.cell(row, 0).text = "负责人签字"
        table.cell(row, 1).text = ""
    document.save(str(path))

    assert restore_repeated_table_headers(path) == 0
    assert not _has_repeat_header(path)


def test_repeated_header_skipped_when_structure_differs(tmp_path):
    """首行与后续合并结构不一致（键值/合并表单）时不标记。"""
    from docx import Document

    from convert_tool.infrastructure.converters.docx_layout_fidelity import (
        restore_repeated_table_headers,
    )

    path = tmp_path / "merged-form.docx"
    document = Document()
    table = document.add_table(rows=3, cols=3)
    for col, value in enumerate(["姓名", "性别", "民族"]):
        table.cell(0, col).text = value
    # 后续行整行合并，gridSpan 与首行不同，且没有两行与首行同构。
    table.cell(1, 0).merge(table.cell(1, 2)).text = "个人简历内容"
    table.cell(2, 0).merge(table.cell(2, 2)).text = "奖惩情况内容"
    document.save(str(path))

    assert restore_repeated_table_headers(path) == 0
    assert not _has_repeat_header(path)


def test_repeated_header_idempotent(tmp_path):
    """已有 tblHeader 时不重复添加，二次执行返回 0。"""
    from docx import Document

    from convert_tool.infrastructure.converters.docx_layout_fidelity import (
        restore_repeated_table_headers,
    )

    path = tmp_path / "idem.docx"
    document = Document()
    table = document.add_table(rows=3, cols=3)
    for col, value in enumerate(["日期", "科目", "成绩"]):
        table.cell(0, col).text = value
    document.save(str(path))

    assert restore_repeated_table_headers(path) == 1
    assert restore_repeated_table_headers(path) == 0

    document = Document(str(path))
    tr_pr = document.tables[0]._tbl.findall(f"{W}tr")[0].find(f"{W}trPr")
    assert len(tr_pr.findall(f"{W}tblHeader")) == 1


def test_repeated_header_long_column_name(tmp_path):
    """带括号说明的长列名（≤20 字）不应被 12 字阈值误杀（评审 T3 模式）。"""
    from docx import Document

    from convert_tool.infrastructure.converters.docx_layout_fidelity import (
        restore_repeated_table_headers,
    )

    path = tmp_path / "long-col.docx"
    document = Document()
    table = document.add_table(rows=4, cols=4)
    headers = ["起止时间", "在何处参加何种形式（脱产/在职）学习", "取得何种证书", "证明人"]
    for col, value in enumerate(headers):
        table.cell(0, col).text = value
    # 空白模板：数据行无文字但 gridSpan 结构与列名一致。
    document.save(str(path))

    assert restore_repeated_table_headers(path) == 1
    assert _has_repeat_header(path)


def test_repeated_header_two_level_group_and_columns(tmp_path):
    """「合并分组标题 + 列名行 + 同构数据」两层表头的前两行都应重复（评审 T11 模式）。"""
    from docx import Document

    from convert_tool.infrastructure.converters.docx_layout_fidelity import (
        restore_repeated_table_headers,
    )

    path = tmp_path / "two-level.docx"
    document = Document()
    table = document.add_table(rows=4, cols=5)
    table.cell(0, 0).merge(table.cell(0, 4)).text = "获奖及获得专利情况"
    for col, value in enumerate(["时间", "名称", "项目", "角色", "颁奖单位"]):
        table.cell(1, col).text = value
    for row in (2, 3):
        for col in range(5):
            table.cell(row, col).text = f"v{row}-{col}"
    document.save(str(path))

    assert restore_repeated_table_headers(path) == 1

    document = Document(str(path))
    trs = document.tables[0]._tbl.findall(f"{W}tr")
    assert trs[0].find(f"{W}trPr/{W}tblHeader") is not None
    assert trs[1].find(f"{W}trPr/{W}tblHeader") is not None
    # 数据行不标记。
    assert trs[2].find(f"{W}trPr/{W}tblHeader") is None


def test_repeated_header_three_level_group_and_columns(tmp_path):
    """三层表头（两级分组 + 列名）的三行都应标记跨页重复。"""
    from docx import Document

    from convert_tool.infrastructure.converters.docx_layout_fidelity import (
        restore_repeated_table_headers,
    )

    path = tmp_path / "three-level.docx"
    document = Document()
    table = document.add_table(rows=5, cols=8)
    table.cell(0, 0).merge(table.cell(0, 3)).text = "上半年"
    table.cell(0, 4).merge(table.cell(0, 7)).text = "下半年"
    for col, value in ((0, "一季度"), (2, "二季度"), (4, "三季度"), (6, "四季度")):
        table.cell(1, col).merge(table.cell(1, col + 1)).text = value
    for col in range(8):
        table.cell(2, col).text = f"{col + 1}月"
    for row in (3, 4):
        for col in range(8):
            table.cell(row, col).text = f"{row}-{col}"
    document.save(str(path))

    assert restore_repeated_table_headers(path) == 1

    document = Document(str(path))
    trs = document.tables[0]._tbl.findall(f"{W}tr")
    assert all(trs[index].find(f"{W}trPr/{W}tblHeader") is not None for index in (0, 1, 2))
    assert trs[3].find(f"{W}trPr/{W}tblHeader") is None


def test_continuation_table_three_level_header_copied(tmp_path):
    """续页缺表头时三层表头一起复制，且原首行数据不被标记为表头。"""
    from docx import Document

    from convert_tool.infrastructure.converters.docx_layout_fidelity import (
        restore_repeated_table_headers,
    )

    path = tmp_path / "continuation-three-level.docx"
    document = Document()
    first = document.add_table(rows=5, cols=4)
    first.cell(0, 0).merge(first.cell(0, 1)).text = "上半年"
    first.cell(0, 2).merge(first.cell(0, 3)).text = "下半年"
    for col, value in ((0, "一季度"), (2, "三季度")):
        first.cell(1, col).merge(first.cell(1, col + 1)).text = value
    for col, value in enumerate(["指标A", "指标B", "指标C", "指标D"]):
        first.cell(2, col).text = value
    for col, value in enumerate(["1", "2", "3", "4"]):
        first.cell(3, col).text = value
    first.cell(4, 0).merge(first.cell(4, 3)).text = ""
    _append_page_section_break(document)
    second = document.add_table(rows=2, cols=4)
    _fill_table(second, [["5", "6", "7", "8"], ["9", "10", "11", "12"]])
    document.save(str(path))

    assert restore_repeated_table_headers(path) == 2

    saved = Document(str(path))
    rows = saved.tables[1]._tbl.findall(f"{W}tr")
    assert len(rows) == 5
    assert saved.tables[1].cell(0, 0).text == "上半年"
    assert saved.tables[1].cell(1, 0).text == "一季度"
    assert saved.tables[1].cell(2, 0).text == "指标A"
    assert all(rows[index].find(f"{W}trPr/{W}tblHeader") is not None for index in (0, 1, 2))
    assert rows[3].find(f"{W}trPr/{W}tblHeader") is None


def test_repeated_header_three_level_rejects_long_group_row(tmp_path):
    """中间分组行若是长句说明，不把它和上方行一起误标成多级表头。"""
    from docx import Document

    from convert_tool.infrastructure.converters.docx_layout_fidelity import (
        restore_repeated_table_headers,
    )

    path = tmp_path / "three-level-long-group.docx"
    document = Document()
    table = document.add_table(rows=4, cols=4)
    table.cell(0, 0).merge(table.cell(0, 3)).text = "汇总"
    table.cell(1, 0).merge(
        table.cell(1, 1)
    ).text = "这里是一段明显超过表头长度限制的说明文字用于验证不把它误标成多级表头请勿采纳"
    table.cell(1, 2).merge(table.cell(1, 3)).text = "其他"
    for col, value in enumerate(["甲", "乙", "丙", "丁"]):
        table.cell(2, col).text = value
    for col in range(4):
        table.cell(3, col).text = str(col)
    document.save(str(path))

    assert restore_repeated_table_headers(path) == 0


def test_repeated_header_group_without_data_grid_not_marked(tmp_path):
    """分组标题+列名后若数据被整行合并、无同构行，不标记（避免误标叙述块，评审 T9）。"""
    from docx import Document

    from convert_tool.infrastructure.converters.docx_layout_fidelity import (
        restore_repeated_table_headers,
    )

    path = tmp_path / "group-no-grid.docx"
    document = Document()
    table = document.add_table(rows=3, cols=4)
    table.cell(0, 0).merge(table.cell(0, 3)).text = "发表论文情况"
    for col, value in enumerate(["名称", "时间", "刊物", "署名"]):
        table.cell(1, col).text = value
    table.cell(2, 0).merge(table.cell(2, 3)).text = "某论文的整行描述与多个段落内容"
    document.save(str(path))

    assert restore_repeated_table_headers(path) == 0
    assert not _has_repeat_header(path)


def test_repeated_header_two_level_idempotent(tmp_path):
    """两层表头重复执行不产生重复标记。"""
    from docx import Document

    from convert_tool.infrastructure.converters.docx_layout_fidelity import (
        restore_repeated_table_headers,
    )

    path = tmp_path / "two-level-idem.docx"
    document = Document()
    table = document.add_table(rows=3, cols=3)
    table.cell(0, 0).merge(table.cell(0, 2)).text = "分组标题"
    for col, value in enumerate(["甲", "乙", "丙"]):
        table.cell(1, col).text = value
    for col in range(3):
        table.cell(2, col).text = str(col)
    document.save(str(path))

    assert restore_repeated_table_headers(path) == 1
    assert restore_repeated_table_headers(path) == 0
    document = Document(str(path))
    for tr in document.tables[0]._tbl.findall(f"{W}tr")[:2]:
        tr_pr = tr.find(f"{W}trPr")
        assert len(tr_pr.findall(f"{W}tblHeader")) == 1


def _make_table_docx(path: Path, rows: list[list[str]]) -> None:
    from docx import Document

    document = Document()
    table = document.add_table(rows=len(rows), cols=len(rows[0]))
    for row_index, values in enumerate(rows):
        for column_index, value in enumerate(values):
            table.cell(row_index, column_index).text = value
    document.save(str(path))


# ---- restore_title_center 测试 ----


def test_restore_title_center_splits_large_font_run(tmp_path):
    """大字号 run 应从混合段落中拆出为独立居中段落。"""
    from docx import Document
    from docx.oxml import OxmlElement
    from docx.shared import Pt

    from convert_tool.infrastructure.converters.docx_layout_fidelity import (
        restore_title_center,
    )

    path = tmp_path / "title.docx"
    document = Document()
    p = document.add_paragraph()
    # 小字号正文 run
    r1 = p.add_run("开票日期：2026年11月12日")
    r1.font.size = Pt(9.5)
    # tab
    tab_run = OxmlElement("w:r")
    tab_run.append(OxmlElement("w:tab"))
    p._p.append(tab_run)
    # 大字号标题 run
    r2 = p.add_run("电子发票（普通发票）")
    r2.font.size = Pt(20)
    document.save(str(path))

    moved = restore_title_center(path)
    assert moved == 1

    document = Document(str(path))
    paragraphs = document.paragraphs
    # 标题段落在前，居中
    title_p = paragraphs[0]
    assert title_p.text.strip() == "电子发票（普通发票）"
    jc = title_p._p.find(f"{W}pPr").find(f"{W}jc")
    assert jc is not None and jc.get(f"{W}val") == "center"
    # 剩余段落含开票日期
    assert any("开票日期" in p.text for p in paragraphs[1:])


def test_restore_title_center_skips_uniform_paragraph(tmp_path):
    """整段都是同一字号时不应拆分。"""
    from docx import Document
    from docx.shared import Pt

    from convert_tool.infrastructure.converters.docx_layout_fidelity import (
        restore_title_center,
    )

    path = tmp_path / "uniform.docx"
    document = Document()
    p = document.add_paragraph()
    r = p.add_run("普通段落")
    r.font.size = Pt(12)
    document.save(str(path))

    moved = restore_title_center(path)
    assert moved == 0


def test_restore_title_center_skips_large_body_document(tmp_path):
    """大字号公文的正文（17–20 pt）不能被当成标题：不拆段、不居中、不撑页数。

    真实样本 `公开-电子病历规范_入院记录_WS_T_500_34.pdf` 正文就是 17.2/20.2 pt，
    旧规则按「≥15pt 即标题」把 382 段拆成 4371 段、61 页撑成 336 页且正文全居中。
    """
    from docx import Document
    from docx.shared import Pt

    from convert_tool.infrastructure.converters.docx_layout_fidelity import (
        restore_title_center,
    )

    path = tmp_path / "large_body.docx"
    document = Document()
    for index in range(20):
        p = document.add_paragraph()
        head = p.add_run("４．１　")
        head.font.size = Pt(17.2)
        body = p.add_run(
            "检查申请单应包含患者基本信息与临床诊断，由申请医师签名后提交。" * (index % 3 + 1)
        )
        body.font.size = Pt(20.2)
    document.save(str(path))

    before = len(Document(str(path)).paragraphs)
    moved = restore_title_center(path)

    document = Document(str(path))
    assert moved == 0
    assert len(document.paragraphs) == before
    centered = [
        p
        for p in document.paragraphs
        if p.paragraph_format.alignment is not None
        and str(p.paragraph_format.alignment).startswith("CENTER")
    ]
    assert centered == []


def test_restore_title_center_merges_consecutive_title_runs(tmp_path):
    """同一标题被样式切成多个 run 时，只应拆成一段，不能一段一个 run。"""
    from docx import Document
    from docx.shared import Pt

    from convert_tool.infrastructure.converters.docx_layout_fidelity import (
        restore_title_center,
    )

    path = tmp_path / "merged.docx"
    document = Document()
    p = document.add_paragraph()
    first = p.add_run("电子发票")
    first.font.size = Pt(20)
    second = p.add_run("（普通发票）")
    second.font.size = Pt(20)
    tail = p.add_run("　开票日期：2026年11月12日")
    tail.font.size = Pt(9.5)
    document.save(str(path))

    moved = restore_title_center(path)
    assert moved == 1

    document = Document(str(path))
    assert document.paragraphs[0].text.strip() == "电子发票（普通发票）"
    assert "开票日期" in document.paragraphs[1].text


# ---- restore_image_position 多图测试 ----


def test_restore_image_position_multi_image_moves_after_table(tmp_path):
    """多图场景下，表格之后的图片段落应移到表格之前。"""
    from docx import Document

    from convert_tool.infrastructure.converters.docx_layout_fidelity import (
        restore_image_position,
    )

    path = tmp_path / "multi_img.docx"
    document = Document()
    # 模拟 pdf2docx 输出：图片段落在表格之后
    img_p1 = document.add_paragraph()
    img_p1._p.append(_make_drawing())
    document.add_paragraph("标题文字")
    table = document.add_table(rows=1, cols=1)
    table.cell(0, 0).text = "表格内容"
    img_p2 = document.add_paragraph()
    img_p2._p.append(_make_drawing())
    document.save(str(path))

    # source_pdf 参数在多图分支里不使用（不读 PDF），传一个假路径即可。
    moved = restore_image_position(path, tmp_path / "fake.pdf")
    assert moved >= 1

    document = Document(str(path))
    body = document.element.body
    elements = list(body)
    # 验证所有图片段落都在表格之前。
    table_index = next(i for i, elem in enumerate(elements) if elem.tag == f"{W}tbl")
    for i, elem in enumerate(elements):
        if elem.tag == f"{W}p" and elem.xpath(".//w:drawing"):
            assert i < table_index, f"图片段落 {i} 在表格 {table_index} 之后"


def _make_drawing():
    """构造一个最小的 w:drawing 元素。"""
    from docx.oxml import OxmlElement

    r = OxmlElement("w:r")
    drawing = OxmlElement("w:drawing")
    r.append(drawing)
    return r


@pytest.mark.skipif(
    not Path("tests/测试文件/电子发票 (6).pdf").is_file(),
    reason="缺少电子发票样本",
)
def test_invoice_degenerate_table_is_restored(tmp_path):
    """电子发票转换后，明细表应有正确的行列结构（8 列）。"""
    from docx import Document

    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.factory import build_converter_registry

    source = Path("tests/测试文件/电子发票 (6).pdf")
    target = tmp_path / "invoice.docx"
    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    build_converter_registry().resolve(key).convert(ConversionContext(key, source, target))

    document = Document(str(target))
    # 找到含「项目名称」的表格行——它应该有 8 列。
    found = False
    for table in document.tables:
        for row in table.rows:
            cells = _physical_cells(row)
            if any("项目名称" in cell for cell in cells):
                assert len(cells) == 8, f"明细表应为 8 列，实际 {len(cells)} 列：{cells}"
                found = True
    assert found, "未找到明细表表头行"


@pytest.mark.skipif(
    not Path("tests/测试文件/电子发票 (6).pdf").is_file(),
    reason="缺少电子发票样本",
)
def test_invoice_title_is_centered(tmp_path):
    """电子发票转换后，「电子发票（普通发票）」标题应居中。"""
    from docx import Document

    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.factory import build_converter_registry

    source = Path("tests/测试文件/电子发票 (6).pdf")
    target = tmp_path / "invoice.docx"
    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    build_converter_registry().resolve(key).convert(ConversionContext(key, source, target))

    document = Document(str(target))
    found = False
    for paragraph in document.paragraphs:
        if "电子发票（普通发票）" in paragraph.text:
            jc = paragraph._p.find(f"{W}pPr")
            align = None
            if jc is not None:
                jc_val = jc.find(f"{W}jc")
                if jc_val is not None:
                    align = jc_val.get(f"{W}val")
            assert align == "center", f"标题未居中：align={align}"
            found = True
            break
    assert found, "未找到标题段落"


def test_restore_image_position_skips_multi_section_document(tmp_path):
    """多节/多页文档不能跨节搬图片，否则各页页眉页脚图和插图会全堆到第一页。"""
    from docx import Document
    from docx.enum.section import WD_SECTION

    from convert_tool.infrastructure.converters.docx_layout_fidelity import (
        restore_image_position,
    )

    path = tmp_path / "multi_section.docx"
    document = Document()
    document.add_paragraph("第一页正文")
    image1 = document.add_paragraph()
    image1._p.append(_make_drawing())
    document.add_section(WD_SECTION.NEW_PAGE)
    document.add_paragraph("第二页正文")
    image2 = document.add_paragraph()
    image2._p.append(_make_drawing())
    document.save(str(path))

    moved = restore_image_position(path, tmp_path / "fake.pdf")
    assert moved == 0

    saved = Document(str(path))
    paragraphs = saved.paragraphs
    first_drawing = next(
        i for i, paragraph in enumerate(paragraphs) if paragraph._p.xpath(".//w:drawing")
    )
    second_drawing = next(
        i
        for i, paragraph in enumerate(paragraphs)
        if i > first_drawing and paragraph._p.xpath(".//w:drawing")
    )
    section_break = next(
        i
        for i, paragraph in enumerate(paragraphs)
        if paragraph._p.find(f"{W}pPr") is not None
        and paragraph._p.find(f"{W}pPr").find(f"{W}sectPr") is not None
    )
    assert first_drawing < section_break < second_drawing


def _append_page_section_break(document) -> None:
    """在文档末尾（body 最终 sectPr 之前）追加一个换页分节段，模拟 pdf2docx 分页。"""
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls

    body = document.element.body
    body[-1].addprevious(
        parse_xml(
            f"<w:p {nsdecls('w')}><w:pPr><w:sectPr>"
            '<w:type w:val="nextPage"/></w:sectPr></w:pPr></w:p>'
        )
    )


def _fill_table(table, rows: list[list[str]]) -> None:
    for row_index, values in enumerate(rows):
        for col_index, value in enumerate(values):
            table.cell(row_index, col_index).text = value


def test_continuation_table_without_header_gets_previous_header(tmp_path):
    """续页无重复表头：复制上一页表头到续表顶部，原首行数据不被误标为表头。"""
    from docx import Document

    from convert_tool.infrastructure.converters.docx_layout_fidelity import (
        restore_repeated_table_headers,
    )

    path = tmp_path / "continuation-no-header.docx"
    document = Document()
    first = document.add_table(rows=3, cols=3)
    _fill_table(
        first,
        [["姓名", "科目", "成绩"], ["小老鼠", "数学", "95"], ["小王", "物理", "88"]],
    )
    _append_page_section_break(document)
    second = document.add_table(rows=3, cols=3)
    _fill_table(
        second,
        [["小李", "英语", "90"], ["小张", "化学", "86"], ["小赵", "生物", "92"]],
    )
    document.save(str(path))

    assert restore_repeated_table_headers(path) == 2

    saved = Document(str(path))
    first_rows = saved.tables[0]._tbl.findall(f"{W}tr")
    second_rows = saved.tables[1]._tbl.findall(f"{W}tr")
    assert first_rows[0].find(f"{W}trPr/{W}tblHeader") is not None
    assert len(second_rows) == 4
    assert [saved.tables[1].cell(0, col).text for col in range(3)] == ["姓名", "科目", "成绩"]
    assert [saved.tables[1].cell(1, col).text for col in range(3)] == ["小李", "英语", "90"]
    assert second_rows[0].find(f"{W}trPr/{W}tblHeader") is not None
    # 原数据行不能被标记成重复表头。
    assert second_rows[1].find(f"{W}trPr/{W}tblHeader") is None

    # 幂等：第二次执行不重复插入表头。
    assert restore_repeated_table_headers(path) == 0
    again = Document(str(path))
    assert len(again.tables[1]._tbl.findall(f"{W}tr")) == 4


def test_continuation_table_two_level_header_copied(tmp_path):
    """续页缺表头时两层表头（分组标题 + 列名）一起复制。"""
    from docx import Document

    from convert_tool.infrastructure.converters.docx_layout_fidelity import (
        restore_repeated_table_headers,
    )

    path = tmp_path / "continuation-two-level.docx"
    document = Document()
    first = document.add_table(rows=4, cols=3)
    first.cell(0, 0).merge(first.cell(0, 2)).text = "成绩明细"
    for col, value in enumerate(["姓名", "科目", "成绩"]):
        first.cell(1, col).text = value
    for row, values in ((2, ["甲", "数学", "90"]), (3, ["乙", "英语", "85"])):
        for col, value in enumerate(values):
            first.cell(row, col).text = value
    _append_page_section_break(document)
    second = document.add_table(rows=2, cols=3)
    _fill_table(second, [["丙", "物理", "78"], ["丁", "化学", "82"]])
    document.save(str(path))

    assert restore_repeated_table_headers(path) == 2

    saved = Document(str(path))
    rows = saved.tables[1]._tbl.findall(f"{W}tr")
    assert len(rows) == 4
    assert saved.tables[1].cell(0, 0).text == "成绩明细"
    assert [saved.tables[1].cell(1, col).text for col in range(3)] == ["姓名", "科目", "成绩"]
    assert all(rows[i].find(f"{W}trPr/{W}tblHeader") is not None for i in (0, 1))
    assert rows[2].find(f"{W}trPr/{W}tblHeader") is None


def test_continuation_table_not_inferred_when_page_has_body_text(tmp_path):
    """上一页表后或下一页表前出现正文时，不按续表补表头。"""
    from docx import Document

    from convert_tool.infrastructure.converters.docx_layout_fidelity import (
        restore_repeated_table_headers,
    )

    path = tmp_path / "not-continuation-text.docx"
    document = Document()
    first = document.add_table(rows=3, cols=3)
    _fill_table(
        first,
        [["姓名", "科目", "成绩"], ["甲", "数学", "90"], ["乙", "英语", "85"]],
    )
    document.add_paragraph("下一节是新表，不是上一张表的续页。")
    _append_page_section_break(document)
    second = document.add_table(rows=2, cols=3)
    _fill_table(second, [["丙", "物理", "78"], ["丁", "化学", "82"]])
    document.save(str(path))

    assert restore_repeated_table_headers(path) == 1  # 只标记第一张表
    saved = Document(str(path))
    assert len(saved.tables[1]._tbl.findall(f"{W}tr")) == 2
    assert saved.tables[1].cell(0, 0).text == "丙"
    assert saved.tables[1]._tbl.findall(f"{W}tr")[0].find(f"{W}trPr/{W}tblHeader") is None


def test_continuation_table_not_inferred_when_grid_differs(tmp_path):
    """两页表列数不同（不是同一张表）时，不复制上一页表头。"""
    from docx import Document

    from convert_tool.infrastructure.converters.docx_layout_fidelity import (
        restore_repeated_table_headers,
    )

    path = tmp_path / "not-continuation-grid.docx"
    document = Document()
    first = document.add_table(rows=3, cols=3)
    _fill_table(
        first,
        [["姓名", "科目", "成绩"], ["甲", "数学", "90"], ["乙", "英语", "85"]],
    )
    _append_page_section_break(document)
    second = document.add_table(rows=2, cols=4)
    _fill_table(
        second,
        [["丙", "物理", "78", "备注一"], ["丁", "化学", "82", "备注二"]],
    )
    document.save(str(path))

    restore_repeated_table_headers(path)
    saved = Document(str(path))
    assert len(saved.tables[1]._tbl.findall(f"{W}tr")) == 2
    assert [saved.tables[1].cell(0, col).text for col in range(4)] == [
        "丙",
        "物理",
        "78",
        "备注一",
    ]
