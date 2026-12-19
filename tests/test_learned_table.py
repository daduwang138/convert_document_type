"""表格结构模型（SLANet+）的单元测试：表带判定、结构解码、降级与端到端。

模型权重随包分发（``tables/models/slanet-plus.onnx``，7.4 MB），所以端到端用例
也是**完全离线**的；权重缺失或环境变量关掉时必须静默退回规则法。
"""

from __future__ import annotations

import io

import pytest
from PIL import Image, ImageDraw

from convert_tool.infrastructure.tables import learned_table
from convert_tool.infrastructure.tables.image_table import CellText, build_table_with_image
from convert_tool.infrastructure.tables.learned_table import (
    _logic_points,
    matrix_from_image_bytes,
    structure_from_image_bytes,
    table_band,
)


def _cells(rows: list[list[str]], x: float = 0.0, y: float = 0.0) -> list[CellText]:
    """把「第几行第几列」铺成等距文本块，模拟 OCR 的区域识别结果。"""
    cells: list[CellText] = []
    for row_index, row in enumerate(rows):
        for column_index, text in enumerate(row):
            left = x + column_index * 120.0
            top = y + row_index * 40.0
            cells.append(CellText(text=text, bbox=(left, top, left + 110.0, top + 30.0)))
    return cells


def test_table_band_accepts_grid_like_rows() -> None:
    cells = _cells([["指标", "2023年", "2024年"], ["营收", "12.3", "15.8"], ["利润", "2.1", "3.4"]])
    band = table_band(cells)
    assert band is not None
    box, band_cells = band
    assert len(band_cells) == 9
    assert box[2] - box[0] > 200


def test_table_band_rejects_single_column_paragraphs() -> None:
    """每排只有一块长文本的正文页不能被当成表格。"""
    cells = [
        CellText(
            text="这是一整段正文，长度足以超过短语上限，说明它属于段落而不是单元格。" * 2,
            bbox=(0.0, index * 40.0, 900.0, index * 40.0 + 30.0),
        )
        for index in range(12)
    ]
    assert table_band(cells) is None


def test_table_band_rejects_too_many_cells() -> None:
    """超过格数上限的「表格」多半是网页式多栏正文。"""
    rows = [[f"格{row}{column}" for column in range(14)] for row in range(14)]
    assert table_band(_cells(rows)) is None


def test_trim_band_drops_leading_paragraph_rows() -> None:
    """表带上方混进来的正文整段（单块、近全宽、够长）要从顶部剥掉。"""
    prose = CellText(
        text="语言模型“ChemDFM”的基础上，进一步构建了面向化学领域的评测基准。" * 2,
        bbox=(0.0, 0.0, 900.0, 30.0),
    )
    band = [
        [prose],
        [_cells([["", ""]])[0]],
        _cells([["指标", "2023年", "2024年"], ["营收", "12.3", "15.8"]])[:3],
    ]
    kept = learned_table._trim_band(band)
    assert len(kept) == 2
    assert kept[0][0].text == ""


def test_trim_band_drops_tail_and_caption_but_keeps_crop_rows() -> None:
    """短句尾和表题从文本块中剥掉，但仍保留在裁图边界口径里。

    若裁图边界也跳过这两行，模型输入尺度变化会让多行格框错位（真实样本
    「射电望远镜…」会被拼进上一行）；保留裁图行、仅在模型输出后清理首尾空行
    并平移合并区，才能同时得到 10×4 和正确文本落位。
    """
    tail = CellText(text="潜力。", bbox=(0.0, 0.0, 110.0, 30.0))
    caption = CellText(text="表 1部分行业领域的高质量数据集价值描述", bbox=(0.0, 40.0, 760.0, 70.0))
    header = _cells([["行业类型", "数量", "描述"]])
    body = _cells([["卫星遥感", "129", "植被覆盖变化监测"]])
    band = [[tail], [caption], header, body]
    kept = learned_table._trim_band(band)
    assert len(kept) == 2
    assert kept[0][0].text == "行业类型"
    assert learned_table._trim_prose_rows(band) == band


def test_trim_boundary_empty_rows_shifts_merges() -> None:
    values = [["", "", ""], ["", "", ""], ["行业", "数量", "描述"], ["卫星", "129", "数据"]]
    merges = ((0, 0, 0, 2), (1, 0, 1, 2))
    trimmed, adjusted = learned_table._trim_boundary_empty_rows(values, merges)
    assert len(trimmed) == 2
    assert adjusted == ()


def test_scale_legend_row_is_not_treated_as_table_data() -> None:
    values = [
        ["地区指标", "样本企业数量", "数据技术企业", "数据应用企业"],
        ["北京", "", "", ""],
        ["高35001000", "500", "400300", "200100"],
    ]
    assert learned_table._is_scale_legend_row(values[-1])
    assert not learned_table._is_scale_legend_row(values[1])
    trimmed, _ = learned_table._trim_scale_legend_rows(values, ())
    assert len(trimmed) == 2

    # JPEG/旋转后色标常被拆成「高」一格 + 纯刻度数字一行，也要一起剥掉
    values.insert(-1, ["高", "", "", ""])
    values[-1] = ["35001000", "500", "400300", "2001000"]
    trimmed, _ = learned_table._trim_scale_legend_rows(values, ())
    assert len(trimmed) == 2


def test_trim_band_keeps_form_field_rows() -> None:
    """表单字段行块很窄，末尾的「注：」说明行也不剥，否则整页表单会被误判成表格。"""
    band = _cells(
        [
            ["姓名：", "张三", "性别：", "男"],
            ["年龄：", "30", "科室：", "内科"],
            ["备注", "", "", ""],
        ]
    )
    rows = [band[index : index + 4] for index in range(0, len(band), 4)]
    note = CellText(text="注：" + "本记录仅作参考" * 6, bbox=(0.0, 200.0, 900.0, 230.0))
    rows.append([note])
    kept = learned_table._trim_band(rows)
    assert kept == rows


def test_logic_points_restores_row_and_column_spans() -> None:
    structure = [
        "<thead>",
        "<tr>",
        "<td",
        ' colspan="2"',
        ">",
        "</td>",
        "<td>",
        "</td>",
        "<td>",
        "</td>",
        "</tr>",
        "</thead>",
        "<tbody>",
        "<tr>",
        "<td",
        ' rowspan="2"',
        ">",
        "</td>",
        "<td>",
        "</td>",
        "<td>",
        "</td>",
        "</tr>",
        "<tr>",
        "<td>",
        "</td>",
        "<td>",
        "</td>",
        "</tr>",
        "</tbody>",
    ]
    points = _logic_points(structure)
    assert points[0] == (0, 0, 0, 1)
    assert points[1] == (0, 2, 0, 2)
    assert points[2] == (0, 3, 0, 3)
    # rowspan=2 的格子占 (1,0)-(2,0)，第二行剩下的格子必须从第 2 列继续
    assert points[3] == (1, 0, 2, 0)
    assert points[4] == (1, 1, 1, 1)
    assert points[5] == (1, 2, 1, 2)
    assert points[6] == (2, 1, 2, 1)
    assert points[7] == (2, 2, 2, 2)


def test_structure_returns_none_when_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONVERT_TABLE_MODEL", "off")
    image = _table_image()
    cells = _cells([["甲", "乙", "丙"], ["1", "2", "3"], ["4", "5", "6"]])
    assert structure_from_image_bytes(image, cells) is None
    assert matrix_from_image_bytes(image, cells) == []


def test_structure_returns_none_when_model_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONVERT_TABLE_MODEL_PATH", "不存在的模型.onnx")
    monkeypatch.setattr(learned_table, "_SESSION", None)
    monkeypatch.setattr(learned_table, "_SESSION_FAILED", False)
    image = _table_image()
    cells = _cells([["甲", "乙", "丙"], ["1", "2", "3"], ["4", "5", "6"]])
    assert structure_from_image_bytes(image, cells) is None


def _table_image() -> bytes:
    """画一张 3×3 带框线的小表：结构模型能识别，规则法也能识别。"""
    image = Image.new("RGB", (420, 160), "white")
    draw = ImageDraw.Draw(image)
    for x in (10, 140, 270, 400):
        draw.line([(x, 10), (x, 150)], fill="black", width=2)
    for y in (10, 57, 104, 150):
        draw.line([(10, y), (400, y)], fill="black", width=2)
    for row in range(3):
        for column in range(3):
            draw.text((30 + column * 130, 24 + row * 47), f"{row}{column}", fill="black")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


@pytest.mark.skipif(learned_table.model_path() is None, reason="未随包分发表格结构模型权重")
def test_structure_end_to_end_offline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CONVERT_TABLE_MODEL", "auto")
    monkeypatch.delenv("CONVERT_TABLE_MODEL_PATH", raising=False)
    monkeypatch.setattr(learned_table, "_SESSION", None)
    monkeypatch.setattr(learned_table, "_SESSION_FAILED", False)
    image = _table_image()
    cells = _cells([["甲", "乙", "丙"], ["1", "2", "3"], ["4", "5", "6"]], x=12.0, y=12.0)
    structure = structure_from_image_bytes(image, cells)
    assert structure is not None
    assert len(structure.values) >= 2
    assert len(structure.values[0]) >= 2
    assert any(cell for row in structure.values for cell in row)


def test_build_table_with_image_keeps_rule_path_when_structure_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """结构模型给不出表时，框线/投影路径的结果必须原样返回，且不带合并区。"""
    monkeypatch.setattr(learned_table, "structure_from_image_bytes", lambda *a, **k: None)
    image = _table_image()
    cells = _cells([["甲", "乙"], ["1", "2"], ["3", "4"]], x=12.0, y=12.0)
    matrix, merges = build_table_with_image(image, cells)
    assert matrix
    assert merges == ()
