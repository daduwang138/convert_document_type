"""批量发票台账：多份发票 → Excel 汇总，含合计公式与未识别清单。"""

from __future__ import annotations

import pytest

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.operations.extraction_ops import invoice_ledger
from convert_tool.infrastructure.operations.ledger import _safe_text, _to_amount


def _invoice_pdf(path, number: str, total: str, tax: str, amount: str) -> None:
    """中文需用 china-s 字体，默认 helv 不含 CJK 会丢字。"""
    import pymupdf

    lines = [
        "增值税电子普通发票",
        f"发票号码: {number}",
        "开票日期: 2026年11月01日",
        f"价税合计: {total}",
        f"税额: {tax}",
        f"金额: {amount}",
        "购买方名称: 甲公司",
        "销售方名称: 乙公司",
    ]
    document = pymupdf.open()
    page = document.new_page()
    for index, text in enumerate(lines):
        page.insert_text((60, 60 + index * 24), text, fontsize=11, fontname="china-s")
    document.save(path)
    document.close()


def _rows(path) -> list[tuple]:
    from openpyxl import load_workbook

    workbook = load_workbook(path)
    try:
        return list(workbook["发票台账"].iter_rows(values_only=True))
    finally:
        workbook.close()


def test_ledger_writes_one_row_per_invoice(tmp_path):
    first = tmp_path / "a.pdf"
    second = tmp_path / "b.pdf"
    _invoice_pdf(first, "11112222", "1130.00", "130.00", "1000.00")
    _invoice_pdf(second, "33334444", "2260.00", "260.00", "2000.00")
    out = tmp_path / "ledger.xlsx"

    invoice_ledger([first, second], out, {})

    rows = _rows(out)
    assert rows[0][0] == "来源文件"
    assert "发票号码" in rows[0]
    assert rows[1][1] == "11112222"
    assert rows[2][1] == "33334444"
    # 金额写成数值，便于 Excel 直接求和
    assert rows[1][4] == 1130.0


def test_ledger_adds_sum_formulas(tmp_path):
    first = tmp_path / "a.pdf"
    _invoice_pdf(first, "11112222", "1130.00", "130.00", "1000.00")
    out = tmp_path / "ledger.xlsx"

    invoice_ledger([first], out, {})

    rows = _rows(out)
    total_row = rows[-1]
    assert total_row[0] == "合计"
    assert total_row[4] == "=SUM(E2:E2)"


def test_ledger_lists_unrecognised_files(tmp_path):
    invoice = tmp_path / "a.pdf"
    _invoice_pdf(invoice, "11112222", "1130.00", "130.00", "1000.00")
    other = tmp_path / "note.pdf"
    import pymupdf

    document = pymupdf.open()
    document.new_page().insert_text((60, 60), "plain note", fontsize=11)
    document.save(other)
    document.close()
    out = tmp_path / "ledger.xlsx"

    invoice_ledger([invoice, other], out, {})

    from openpyxl import load_workbook

    workbook = load_workbook(out)
    try:
        skipped = list(workbook["未识别"].iter_rows(values_only=True))
    finally:
        workbook.close()
    assert ("note.pdf", "未识别到发票字段") in skipped


def test_ledger_rejects_when_nothing_recognised(tmp_path):
    other = tmp_path / "note.pdf"
    import pymupdf

    document = pymupdf.open()
    document.new_page().insert_text((60, 60), "plain note", fontsize=11)
    document.save(other)
    document.close()

    with pytest.raises(InvalidOperationInputError, match="未从任何文件"):
        invoice_ledger([other], tmp_path / "ledger.xlsx", {})


def test_ledger_marks_scanned_files_without_text_layer(tmp_path):
    import pymupdf

    blank = tmp_path / "scan.pdf"
    document = pymupdf.open()
    document.new_page()
    document.save(blank)
    document.close()
    invoice = tmp_path / "a.pdf"
    _invoice_pdf(invoice, "11112222", "1130.00", "130.00", "1000.00")
    out = tmp_path / "ledger.xlsx"

    invoice_ledger([blank, invoice], out, {})

    from openpyxl import load_workbook

    workbook = load_workbook(out)
    try:
        skipped = list(workbook["未识别"].iter_rows(values_only=True))
    finally:
        workbook.close()
    assert any("scan.pdf" == row[0] and "OCR" in row[1] for row in skipped)


def test_safe_text_blocks_formula_injection():
    assert _safe_text("=cmd|' /C calc'!A1").startswith("'")
    assert _safe_text("+1234").startswith("'")
    assert _safe_text("@SUM(A1)").startswith("'")
    assert _safe_text("正常文本") == "正常文本"


def test_to_amount_strips_currency_and_commas():
    assert _to_amount("¥ 1,130.00") == 1130.0
    assert _to_amount("￥2,260") == 2260.0
    assert _to_amount("") == ""
    assert _to_amount("不是数字") == "不是数字"


def test_ledger_is_registered_as_multi_file_operation():
    from convert_tool.domain.value_objects import OperationType
    from convert_tool.infrastructure.operations.factory import build_operation_registry

    items = {item.operation: item for item in build_operation_registry().capabilities()}
    capability = items[OperationType.INVOICE_LEDGER]
    assert capability.category == "数据抽取"
    assert capability.result_format.value == "xlsx"
    assert capability.max_files is None  # 不限文件数


def test_ledger_records_original_filename(tmp_path):
    from convert_tool.infrastructure.operations.source_names import bind_source_names

    stored = tmp_path / "006353a59c.pdf"
    _invoice_pdf(stored, "11112222", "1130.00", "130.00", "1000.00")
    out = tmp_path / "ledger.xlsx"
    with bind_source_names([(stored, "进项发票-11月.pdf")]):
        invoice_ledger([stored], out, {})
    rows = _rows(out)
    assert rows[1][0] == "进项发票-11月.pdf"
