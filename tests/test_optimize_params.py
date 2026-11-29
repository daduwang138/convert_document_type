"""OptimizeParams 值对象：pdf_optimize 参数的类型化解析与校验（D2 试点）。"""

from __future__ import annotations

import dataclasses

import pytest

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.operations.params import OptimizeParams


def test_defaults_when_empty():
    opts = OptimizeParams.from_mapping({})
    assert (opts.mode, opts.level, opts.threshold) == ("basic", "medium", 180)


def test_parses_valid_values():
    opts = OptimizeParams.from_mapping({"mode": "enhance", "level": "high", "threshold": "0"})
    assert opts.mode == "enhance"
    assert opts.level == "high"
    assert opts.threshold == 0


def test_is_frozen():
    opts = OptimizeParams.from_mapping({})
    with pytest.raises(dataclasses.FrozenInstanceError):
        opts.mode = "strong"  # type: ignore[misc]


@pytest.mark.parametrize("value", ["bogus", "Strong"])
def test_rejects_bad_mode(value):
    with pytest.raises(InvalidOperationInputError, match="mode"):
        OptimizeParams.from_mapping({"mode": value})


@pytest.mark.parametrize("value", ["ultra", "LOW"])
def test_rejects_bad_level(value):
    with pytest.raises(InvalidOperationInputError, match="level"):
        OptimizeParams.from_mapping({"level": value})


@pytest.mark.parametrize("value", ["999", "-1", "abc"])
def test_rejects_bad_threshold(value):
    with pytest.raises(InvalidOperationInputError, match="threshold"):
        OptimizeParams.from_mapping({"threshold": value})
