"""自动脱敏：敏感信息识别、校验位防误报、底层删除。"""

from __future__ import annotations

import pytest

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.operations.params import CleanupParams
from convert_tool.infrastructure.operations.security import smart_redact
from convert_tool.infrastructure.operations.sensitive import (
    find_sensitive,
    parse_types,
    valid_bank_card,
    valid_id_card,
)

# 真实通过 Luhn 的测试卡号（Visa 常见测试值）。
VALID_CARD = "4111111111111111"
VALID_ID = "11010519491231002X"


def _pdf_with(path, lines: list[str]) -> None:
    import pymupdf

    document = pymupdf.open()
    page = document.new_page()
    for index, text in enumerate(lines):
        page.insert_text((72, 72 + index * 28), text)
    document.save(path)
    document.close()


def _text(path) -> str:
    import pymupdf

    document = pymupdf.open(path)
    try:
        return document[0].get_text()
    finally:
        document.close()


def test_valid_id_card_checksum():
    assert valid_id_card(VALID_ID) is True
    assert valid_id_card("123456789012345678") is False
    assert valid_id_card("11010519491231002") is False


def test_valid_bank_card_uses_luhn():
    assert valid_bank_card(VALID_CARD) is True
    assert valid_bank_card("1234567890123456") is False  # 订单号不应误判


def test_find_sensitive_detects_all_types():
    text = f"电话 13812345678 邮箱 a.b@test.com 卡号 {VALID_CARD} 证件 {VALID_ID}"
    found = dict(find_sensitive(text, ("phone", "email", "bank_card", "id_card")))
    assert found["phone"] == "13812345678"
    assert found["email"] == "a.b@test.com"
    assert found["bank_card"] == VALID_CARD
    assert found["id_card"] == VALID_ID


def test_parse_types_rejects_unknown():
    assert parse_types("") == ("id_card", "phone", "bank_card", "email")
    assert parse_types("phone") == ("phone",)
    with pytest.raises(ValueError, match="不支持"):
        parse_types("passport")


def test_smart_redact_removes_sensitive_but_keeps_others(tmp_path):
    pdf = tmp_path / "in.pdf"
    _pdf_with(
        pdf,
        [
            "Name: Zhang San",
            "Phone: 13812345678",
            "Email: zhang@example.com",
            "Order: 1234567890123456",
        ],
    )
    out = tmp_path / "out.pdf"

    smart_redact([pdf], out, CleanupParams.from_mapping({}))

    text = _text(out)
    assert "13812345678" not in text
    assert "zhang@example.com" not in text
    assert "Zhang San" in text  # 姓名不误删
    assert "1234567890123456" in text  # 订单号不误删


def test_smart_redact_respects_type_filter(tmp_path):
    pdf = tmp_path / "in.pdf"
    _pdf_with(pdf, ["Phone: 13812345678", "Email: zhang@example.com"])
    out = tmp_path / "out.pdf"

    smart_redact([pdf], out, CleanupParams.from_mapping({"types": "phone"}))

    text = _text(out)
    assert "13812345678" not in text
    assert "zhang@example.com" in text  # 未选邮箱类型，应保留


def test_smart_redact_reports_when_nothing_found(tmp_path):
    pdf = tmp_path / "in.pdf"
    _pdf_with(pdf, ["No sensitive data here"])
    with pytest.raises(InvalidOperationInputError, match="未检测到"):
        smart_redact([pdf], tmp_path / "out.pdf", CleanupParams.from_mapping({}))


def test_smart_redact_rejects_unknown_type(tmp_path):
    pdf = tmp_path / "in.pdf"
    _pdf_with(pdf, ["Phone: 13812345678"])
    with pytest.raises(InvalidOperationInputError, match="不支持"):
        smart_redact([pdf], tmp_path / "out.pdf", CleanupParams.from_mapping({"types": "passport"}))


def test_smart_redact_is_registered():
    from convert_tool.domain.value_objects import OperationType
    from convert_tool.infrastructure.operations.factory import build_operation_registry

    items = {item.operation: item for item in build_operation_registry().capabilities()}
    assert OperationType.CONTENT_CLEANUP in items
    assert items[OperationType.CONTENT_CLEANUP].category == "安全与表单"
