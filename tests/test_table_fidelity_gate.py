"""表格保真门禁：跨页表格与「整段叙述被误判成退化行」不得丢字。

背景：`申报评审信息_表格跨页.pdf`（25 页，表格跨页）曾因 `restore_degenerate_tables`
把整段叙述的合并单元格当成退化行重建，字符召回只有 0.7666；加上覆盖度守卫后
回到 0.9998。这两个用例分别锁住守卫逻辑和真实跨页样本。
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CROSS_PAGE_SAMPLE = ROOT / "tests" / "测试文件" / "申报评审信息_表格跨页.pdf"


def _single_cell_row(text: str):
    from docx import Document

    document = Document()
    table = document.add_table(rows=1, cols=1)
    table.cell(0, 0).text = text
    return table.rows[0]


def test_matrix_covers_row_rejects_partial_rebuild():
    """重建矩阵装不下原行文字时必须判为不覆盖，宁可保留原行也不能丢字。"""
    from convert_tool.infrastructure.converters.docx_layout_fidelity import _matrix_covers_row

    row = _single_cell_row(
        "小老鼠，硕士研究生学历，现任西安信息职业大学计算机与大模型学院专任教师。"
    )
    assert not _matrix_covers_row(row, [["小老鼠", "硕士研究生"]])
    assert _matrix_covers_row(
        row, [["小老鼠", "硕士研究生学历，现任西安信息职业大学计算机与大模型学院专任教师。"]]
    )


def test_cross_page_table_keeps_text():
    """真实跨页表格样本：PDF→DOCX 的实质字符召回必须 ≥ 0.99。"""
    if not CROSS_PAGE_SAMPLE.is_file():
        import pytest

        pytest.skip("未找到跨页表格样本（tests/测试文件/申报评审信息_表格跨页.pdf）")

    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.factory import build_converter_registry
    from tools.eval_conversion import char_recall
    from tools.eval_fidelity_baseline import content_only, docx_text, pdf_pages_and_text

    _, reference = pdf_pages_and_text(CROSS_PAGE_SAMPLE)
    output = Path(tempfile.mkdtemp()) / "跨页表格.docx"
    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    build_converter_registry().resolve(key).convert(
        ConversionContext(key, CROSS_PAGE_SAMPLE, output)
    )

    recall = char_recall(content_only(reference), content_only(docx_text(output)))
    assert recall >= 0.99, f"跨页表格丢字，字符召回 {recall:.4f}"
