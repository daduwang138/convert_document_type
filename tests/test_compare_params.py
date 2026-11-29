"""CompareParams / ClassifyParams 值对象：比较与分类参数的类型化解析（D2 收尾）。"""

from __future__ import annotations

import pytest

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.operations.params import ClassifyParams, CompareParams


def test_compare_defaults():
    opts = CompareParams.from_mapping({})
    assert opts.mode == "diff"
    assert opts.context_lines == 3
    assert opts.dpi == 1


def test_compare_parses_fields():
    opts = CompareParams.from_mapping({"mode": "score", "context_lines": "5", "dpi": "2"})
    assert opts.mode == "score"
    assert opts.context_lines == 5
    assert opts.dpi == 2


@pytest.mark.parametrize("value", ["bogus", "Diff"])
def test_compare_rejects_bad_mode(value):
    with pytest.raises(InvalidOperationInputError, match="mode"):
        CompareParams.from_mapping({"mode": value})


def test_compare_rejects_bad_dpi():
    with pytest.raises(InvalidOperationInputError, match="dpi"):
        CompareParams.from_mapping({"dpi": "9"})


def test_classify_default_and_range():
    assert ClassifyParams.from_mapping({}).min_fields == 2
    assert ClassifyParams.from_mapping({"min_fields": "5"}).min_fields == 5
    with pytest.raises(InvalidOperationInputError, match="min_fields"):
        ClassifyParams.from_mapping({"min_fields": "0"})
