"""PasswordParams / FormParams 值对象：安全与表单参数的类型化解析（D2 迁移）。"""

from __future__ import annotations

import pytest

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.operations.params import CleanupParams, FormParams, PasswordParams


def test_password_defaults():
    opts = PasswordParams.from_mapping({})
    assert opts.action == "encrypt"
    assert (opts.user_pw, opts.owner_pw, opts.password) == ("", "", "")


def test_password_parses_fields():
    opts = PasswordParams.from_mapping(
        {"action": "decrypt", "user_pw": "u", "owner_pw": "o", "password": "p"}
    )
    assert opts.action == "decrypt"
    assert opts.user_pw == "u"
    assert opts.owner_pw == "o"
    assert opts.password == "p"


@pytest.mark.parametrize("value", ["bogus", "Encrypt"])
def test_password_rejects_bad_action(value):
    with pytest.raises(InvalidOperationInputError, match="action"):
        PasswordParams.from_mapping({"action": value})


def test_form_parses_object_and_coerces_values():
    opts = FormParams.from_mapping({"fields": '{"name": "张三", "age": 30}'})
    assert opts.fields == {"name": "张三", "age": "30"}


def test_form_rejects_empty():
    with pytest.raises(InvalidOperationInputError, match="fields"):
        FormParams.from_mapping({})


def test_form_rejects_invalid_json():
    with pytest.raises(InvalidOperationInputError, match="JSON"):
        FormParams.from_mapping({"fields": "{bad"})


@pytest.mark.parametrize("raw", ["[1, 2]", '"text"', "123", "null"])
def test_form_rejects_non_object_json(raw):
    """非对象 JSON 应返回 400，而非 .items() AttributeError 导致的 500。"""
    with pytest.raises(InvalidOperationInputError, match="对象"):
        FormParams.from_mapping({"fields": raw})


def test_cleanup_defaults():
    opts = CleanupParams.from_mapping({})
    assert opts.mode == "watermark"
    assert opts.text == ""
    assert opts.types == ""
    assert opts.min_pages is None


def test_cleanup_parses_fields():
    opts = CleanupParams.from_mapping(
        {"mode": "sensitive", "text": "a,b", "types": "phone", "min_pages": "3"}
    )
    assert opts.mode == "sensitive"
    assert opts.text == "a,b"
    assert opts.types == "phone"
    assert opts.min_pages == 3


@pytest.mark.parametrize("value", ["bogus", "Watermark"])
def test_cleanup_rejects_bad_mode(value):
    with pytest.raises(InvalidOperationInputError, match="mode"):
        CleanupParams.from_mapping({"mode": value})


def test_cleanup_rejects_bad_min_pages():
    with pytest.raises(InvalidOperationInputError, match="min_pages"):
        CleanupParams.from_mapping({"min_pages": "999"})
