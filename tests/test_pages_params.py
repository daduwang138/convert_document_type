"""pages 家族值对象：页面操作参数的类型化解析（D2 迁移）。"""

from __future__ import annotations

import pytest

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.operations.params import (
    CropParams,
    PageEditParams,
    PageNumberParams,
    RotateParams,
    WatermarkParams,
)


def test_page_number_defaults():
    opts = PageNumberParams.from_mapping({})
    assert opts.position == "bottom"
    assert opts.start == 1


def test_page_number_rejects_bad_position():
    with pytest.raises(InvalidOperationInputError, match="position"):
        PageNumberParams.from_mapping({"position": "middle"})


def test_rotate_defaults_and_validation():
    assert RotateParams.from_mapping({}).angle == 90
    assert RotateParams.from_mapping({"angle": "270"}).angle == 270
    with pytest.raises(InvalidOperationInputError, match="90 的倍数"):
        RotateParams.from_mapping({"angle": "45"})


def test_crop_defaults_and_edges():
    opts = CropParams.from_mapping({})
    assert (opts.left, opts.right, opts.top, opts.bottom) == (0, 0, 0, 0)
    opts = CropParams.from_mapping({"left": "10", "right": "20", "top": "5", "bottom": "15"})
    assert (opts.left, opts.right, opts.top, opts.bottom) == (10, 20, 5, 15)
    with pytest.raises(InvalidOperationInputError, match="left"):
        CropParams.from_mapping({"left": "99"})


def test_watermark_requires_text():
    with pytest.raises(InvalidOperationInputError, match="text"):
        WatermarkParams.from_mapping({})
    opts = WatermarkParams.from_mapping({"text": "内部资料", "opacity": "30"})
    assert opts.text == "内部资料"
    assert opts.opacity == 30


def test_page_edit_defaults_and_validation():
    opts = PageEditParams.from_mapping({"action": "delete", "pages": "1-3"})
    assert opts.action == "delete"
    assert opts.pages == "1-3"
    with pytest.raises(InvalidOperationInputError, match="action"):
        PageEditParams.from_mapping({"action": "merge"})
