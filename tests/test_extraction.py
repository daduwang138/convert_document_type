"""领域模板字段抽取：发票 / 合同 / 简历 → 结构稳定的 JSON。"""

from __future__ import annotations

import json

import pytest

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.operations.extraction import extract, parse_template
from convert_tool.infrastructure.operations.extraction_ops import extract_fields


def _pdf(path, lines: list[str]) -> None:
    """构造带文本层的 PDF。中文必须用 china-s 字体，否则默认 helv 不含 CJK 会丢字。"""
    import pymupdf

    document = pymupdf.open()
    page = document.new_page()
    for index, text in enumerate(lines):
        page.insert_text((60, 60 + index * 24), text, fontsize=11, fontname="china-s")
    document.save(path)
    document.close()


INVOICE_LINES = [
    "增值税电子普通发票",
    "发票代码: 031002100311",
    "发票号码: 12345678",
    "开票日期: 2026年11月20日",
    "购买方名称: 某某科技有限公司",
    "销售方名称: 另一家服务有限公司",
    "金额: 1000.00",
    "税额: 130.00",
    "价税合计: 1130.00",
]

CONTRACT_LINES = [
    "合同编号: HT-2026-0012",
    "合同名称: 技术服务合同",
    "甲方（委托方）: 甲公司",
    "乙方（受托方）: 乙公司",
    "签订日期: 2026-11-01",
    "合同金额: 58000.00",
]

RESUME_LINES = [
    "姓名: 张三",
    "电话 13812345678",
    "邮箱 zs@example.com",
    "学历: 硕士",
    "工作年限: 5年",
]


def test_extract_invoice_fields_from_text():
    template = parse_template("invoice")
    values = extract("\n".join(INVOICE_LINES), template)

    assert values["invoice_number"] == "12345678"
    assert values["invoice_code"] == "031002100311"
    assert values["invoice_date"] == "2026年11月20日"
    assert values["total_amount"] == "1130.00"
    assert values["tax_amount"] == "130.00"
    assert values["amount"] == "1000.00"
    assert values["buyer"] == "某某科技有限公司"
    assert values["seller"] == "另一家服务有限公司"


def test_extract_contract_fields_from_text():
    values = extract("\n".join(CONTRACT_LINES), parse_template("contract"))

    assert values["contract_number"] == "HT-2026-0012"
    assert values["contract_name"] == "技术服务合同"
    assert values["party_a"] == "甲公司"
    assert values["party_b"] == "乙公司"
    assert values["sign_date"] == "2026-11-01"
    assert values["amount"] == "58000.00"


def test_extract_resume_fields_from_text():
    values = extract("\n".join(RESUME_LINES), parse_template("resume"))

    assert values["name"] == "张三"
    assert values["phone"] == "13812345678"
    assert values["email"] == "zs@example.com"
    assert values["education"] == "硕士"
    assert values["experience"] == "5"


def test_parse_template_rejects_unknown():
    with pytest.raises(ValueError, match="未知模板"):
        parse_template("passport")
    with pytest.raises(ValueError, match="需要 template"):
        parse_template("")


def test_extract_fields_writes_structured_json(tmp_path):
    pdf = tmp_path / "invoice.pdf"
    _pdf(pdf, INVOICE_LINES)
    out = tmp_path / "extracted.json"

    extract_fields([pdf], out, {"template": "invoice"})

    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["template"] == "invoice"
    assert payload["template_label"] == "发票"
    assert payload["coverage"] == "8/8"
    assert payload["missing"] == []
    assert payload["fields"]["invoice_number"] == "12345678"


def test_extract_fields_reports_missing_fields(tmp_path):
    pdf = tmp_path / "partial.pdf"
    _pdf(pdf, ["发票号码: 87654321", "开票日期: 2026-01-02"])
    out = tmp_path / "extracted.json"

    extract_fields([pdf], out, {"template": "invoice"})

    payload = json.loads(out.read_text(encoding="utf-8"))
    assert payload["fields"] == {"invoice_number": "87654321", "invoice_date": "2026-01-02"}
    assert "total_amount" in payload["missing"]
    assert payload["coverage"] == "2/8"


def test_extract_fields_rejects_mismatched_template(tmp_path):
    pdf = tmp_path / "invoice.pdf"
    _pdf(pdf, INVOICE_LINES)

    with pytest.raises(InvalidOperationInputError, match="模板与文档类型匹配"):
        extract_fields([pdf], tmp_path / "out.json", {"template": "resume"})


def test_extract_fields_requires_text_layer(tmp_path):
    import pymupdf

    pdf = tmp_path / "scan.pdf"
    document = pymupdf.open()
    document.new_page()
    document.save(pdf)
    document.close()

    with pytest.raises(InvalidOperationInputError, match="没有文本层"):
        extract_fields([pdf], tmp_path / "out.json", {"template": "invoice"})


def test_extract_fields_rejects_unknown_template(tmp_path):
    pdf = tmp_path / "a.pdf"
    _pdf(pdf, INVOICE_LINES)

    with pytest.raises(InvalidOperationInputError, match="未知模板"):
        extract_fields([pdf], tmp_path / "out.json", {"template": "nope"})


def test_extract_fields_is_registered():
    from convert_tool.domain.value_objects import OperationType
    from convert_tool.infrastructure.operations.factory import build_operation_registry

    items = {item.operation: item for item in build_operation_registry().capabilities()}
    capability = items[OperationType.EXTRACT_FIELDS]
    assert capability.category == "数据抽取"
    assert capability.result_format.value == "json"


def test_invoice_label_and_value_on_same_line(tmp_path):
    """标签与值在同一行不同 x（内容流顺序颠倒）时仍应抽到。"""
    import pymupdf

    source = tmp_path / "invoice.pdf"
    document = pymupdf.open()
    page = document.new_page()
    # 值先插入（x 大），标签后插入（x 小）→ get_text("text") 输出顺序颠倒。
    page.insert_text((300, 100), "12345678", fontname="china-s", fontsize=11)
    page.insert_text((60, 100), "发票号码:", fontname="china-s", fontsize=11)
    document.save(source)
    document.close()

    target = tmp_path / "fields.json"
    extract_fields([source], target, {"template": "invoice"})

    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["fields"].get("invoice_number") == "12345678"


def test_extract_fields_reports_original_filename(tmp_path):
    from convert_tool.infrastructure.operations.source_names import bind_source_names

    stored = tmp_path / "006353a59c.pdf"
    _pdf(stored, INVOICE_LINES)
    target = tmp_path / "fields.json"
    with bind_source_names([(stored, "电子发票.pdf")]):
        extract_fields([stored], target, {"template": "invoice"})
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["source"] == "电子发票.pdf"
