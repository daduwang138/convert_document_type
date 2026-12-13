"""PDF 字体名映射测试：内嵌子集名要落回系统字体，中文按字形分类。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from convert_tool.infrastructure.converters.pdf_font_map import map_font  # noqa: E402


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Helvetica", "Arial"),
        ("ABCDEF+Arial-BoldMT", "Arial"),
        ("TimesNewRomanPSMT", "Times New Roman"),
        ("ABCDEF+Times-Roman", "Times New Roman"),
        ("Courier", "Courier New"),
        ("CMMI10", "Cambria Math"),
        ("MSBM10", "Cambria Math"),
        ("SimSun", "SimSun"),
        ("ABCDEF+SimSun", "SimSun"),
        ("Microsoft YaHei", "Microsoft YaHei"),
        ("FZShuSong-Z01", "SimSun"),
        ("FZKai-Z03", "KaiTi"),
        ("FZHei-B01", "SimHei"),
    ],
)
def test_map_font(name, expected):
    assert map_font(name) == expected


def test_map_font_falls_back_to_sans():
    assert map_font("SFRM1000") == "Arial"
    assert map_font("") == "Arial"
    assert map_font(None) == "Arial"


def test_map_font_never_returns_embedded_subset_name():
    """任何映射结果都不能带 `ABCDEF+` 子集前缀，否则 Word 找不到字体就乱替换。"""
    for name in ("ABCDEF+SFRM1000", "XYZABC+Calibri", "QWRTTY+SimHei"):
        assert "+" not in map_font(name)
