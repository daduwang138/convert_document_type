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
        # TeX 正文数学的斜体/符号字宽按 Times 设计，落 Cambria Math 反而更宽：
        # arxiv_math_pr_01 p6 实测 dw 均值 0.108 → 0.047
        ("CMMI10", "Times New Roman"),
        ("CMSY10", "Times New Roman"),
        ("LMMathItalic10-Regular", "Times New Roman"),
        ("LMMathSymbols10-Regular", "Times New Roman"),
        ("LMMathExtension10-Regula", "Times New Roman"),
        ("EUFM10", "Times New Roman"),
        # AMS 黑体数学的私有字形不在 Times 里，留 Cambria Math
        ("MSBM10", "Cambria Math"),
        ("MSAM10", "Cambria Math"),
        ("SimSun", "SimSun"),
        ("ABCDEF+SimSun", "SimSun"),
        ("Microsoft YaHei", "Microsoft YaHei"),
        ("FZShuSong-Z01", "SimSun"),
        ("FZKai-Z03", "KaiTi"),
        ("FZHei-B01", "SimHei"),
        # 方正型号名（不带拼音）——中文报告类的主力正文，原来全落到 Arial
        ("FZBSK--GBK1-0", "SimSun"),
        ("FZSSJW--GB1-0", "SimSun"),
        ("FZFSK--GBK1-0", "FangSong"),
        ("FZKTJW--GB1-0", "KaiTi"),
        # LaTeX 衬线：NimbusRom / Charter / Computer Modern 的罗马体都是 Times 类，
        # 落到 Arial 会让行宽比源宽 9% 以上（arXiv 实测 dw 中位 +0.094）
        ("NimbusRomNo9L-Regu", "Times New Roman"),
        ("NimbusRomNo9L-Medi", "Times New Roman"),
        ("NimbusSanL-Regu", "Arial"),
        # URW 的 Courier 克隆：arXiv 代码块，落到 Arial 会让代码行短 20%
        ("NimbusMonL-Regu", "Courier New"),
        ("NimbusMonoPS-Regular", "Courier New"),
        ("CharterBT-Roman", "Times New Roman"),
        ("CMR10", "Times New Roman"),
        ("CMBX12", "Times New Roman"),
        ("CMSS10", "Arial"),
        ("TeXGyreTermes-Regular", "Times New Roman"),
        ("LMRoman10-Regular", "Times New Roman"),
        # 统计公报常见西文字体：数字宽约 0.49 em，落 Arial（0.556 em）行宽偏大
        ("NEU-B3-Regular", "Times New Roman"),
        ("NEU-HZ-Regular", "Times New Roman"),
    ],
)
def test_map_font(name, expected):
    assert map_font(name) == expected


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("宋体", "SimSun"),
        ("黑体", "SimHei"),
        ("楷体", "KaiTi"),
        ("仿宋_GB2312", "FangSong"),
        ("微软雅黑", "Microsoft YaHei"),
    ],
)
def test_map_font_repairs_utf8_as_latin1(name, expected):
    """字体名若把 UTF-8 字节当 Latin-1 塞进 PDF，PyMuPDF 解出来是 `å®‹ä½“` 这类乱码。

    不修就一路落到 Arial，中文连字形都变了。
    """
    assert map_font(name.encode("utf-8").decode("latin-1")) == expected


def test_map_font_falls_back_to_sans():
    """完全未知的字体才落 Arial；LaTeX 的 SFRM/SFTI 是衬线，不能再当「未知」处理。"""
    assert map_font("SFRM1000") == "Times New Roman"
    assert map_font("SomeUnknownFont-Xyz") == "Arial"
    assert map_font("") == "Arial"
    assert map_font(None) == "Arial"


def test_map_font_never_returns_embedded_subset_name():
    """任何映射结果都不能带 `ABCDEF+` 子集前缀，否则 Word 找不到字体就乱替换。"""
    for name in ("ABCDEF+SFRM1000", "XYZABC+Calibri", "QWRTTY+SimHei"):
        assert "+" not in map_font(name)
