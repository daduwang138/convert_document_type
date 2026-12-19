"""PDF 字体名 → Word 可用字体的映射。

为什么需要：PDF 里存的是内嵌字体子集的内部名（`SFRM1000`、`ABCDEF+SimSun`、`CMMI10`），
这些名字在用户机器上并不存在。直接把原名写进 DOCX，Word 会按「找不到就随便挑一个」处理
——实测 10 pt 的 `SFRM1000` 被替换成 Segoe Print，字宽多 20%、行框高 74%，块 IoU 直接被
拉低。Acrobat / Word PDF Reflow 的做法是按字体族落回**度量兼容的系统字体**，本模块做同一件事：
衬线 → Times New Roman，无衬线 → Arial，等宽 → Courier New，数学符号 → Cambria Math，
中文按宋/黑/楷/仿分类落到系统自带的四种字体。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from functools import lru_cache

_DEFAULT_SANS = "Arial"
_DEFAULT_SERIF = "Times New Roman"
_DEFAULT_MONO = "Courier New"
_DEFAULT_MATH = "Cambria Math"
# TeX 正文数学（CMMI/CMSY、STIX）落 Times：Computer Modern 数学斜体的字宽本来就按 Times
# 设计（两者 x-height 与斜体步进接近），而 Cambria Math 的字符宽度表更宽更统一。
# 实测 arxiv_math_pr_01 第 6 页：Cambria Math 的 dw 均值 0.108 / p90 0.251，
# Times New Roman 只有 0.047 / 0.121，且命中率更高（39 → 46 行）。
_DEFAULT_MATH_TEXT = "Times New Roman"
_DEFAULT_CJK = "SimSun"

_ALIASES: dict[str, str] = {
    # 拉丁：常见商业字体与它们的 PostScript 名
    "arial": "Arial",
    "arialmt": "Arial",
    "arialnarrow": "Arial Narrow",
    "helvetica": "Arial",
    "helveticaneue": "Arial",
    "calibri": "Calibri",
    "cambria": "Cambria",
    "candara": "Candara",
    "georgia": "Georgia",
    "verdana": "Verdana",
    "tahoma": "Tahoma",
    "trebuchet": "Trebuchet MS",
    "segoeui": "Segoe UI",
    "garamond": "Garamond",
    "palatino": "Palatino Linotype",
    "bookantiqua": "Book Antiqua",
    "times": "Times New Roman",
    "timesnewroman": "Times New Roman",
    "timesnewromanpsmt": "Times New Roman",
    "timesroman": "Times New Roman",
    "nimbusroman": "Times New Roman",
    "liberationserif": "Times New Roman",
    "liberationsans": "Arial",
    "freeserif": "Times New Roman",
    "freesans": "Arial",
    # 等宽
    "courier": "Courier New",
    "couriernew": "Courier New",
    "couriernewpsmt": "Courier New",
    "consolas": "Consolas",
    "monaco": "Consolas",
    "menlo": "Consolas",
    "dejavusansmono": "Consolas",
    "liberationmono": "Courier New",
    # 中文
    "simsun": "SimSun",
    "nsimsun": "NSimSun",
    "songti": "SimSun",
    "stsong": "SimSun",
    "song": "SimSun",
    "mingliu": "SimSun",
    "microsoftyahei": "Microsoft YaHei",
    "msyh": "Microsoft YaHei",
    "yahei": "Microsoft YaHei",
    "simhei": "SimHei",
    "heiti": "SimHei",
    "stheiti": "SimHei",
    "kaiti": "KaiTi",
    "stkaiti": "KaiTi",
    "fangsong": "FangSong",
    "stfangsong": "FangSong",
    "dengxian": "DengXian",
    "notosanscjk": "Microsoft YaHei",
    "notoserifcjk": "SimSun",
    "sourcehansans": "Microsoft YaHei",
    "sourcehanserif": "SimSun",
    # 数学 / 符号：AMS 与 Adobe Symbol 的私有字形不在 Times 里，留给 Cambria Math
    "cmmi": _DEFAULT_MATH_TEXT,
    "cmsy": _DEFAULT_MATH_TEXT,
    "msam": _DEFAULT_MATH,
    "msbm": _DEFAULT_MATH,
    "stix": _DEFAULT_MATH_TEXT,
    "stixmath": _DEFAULT_MATH_TEXT,
    "symbol": _DEFAULT_MATH,
    "wingdings": "Segoe UI Symbol",
    "dejavusans": "Arial",
    "dejavuserif": "Times New Roman",
}

_SERIF_HINTS = (
    "times",
    "serif",
    "roman",
    "garamond",
    "georgia",
    "baskerville",
    "book",
    # URW 的 Times 克隆，`NimbusRomNo9L-Regu` 归一后是 `nimbusromno9lregu`，
    # 里面没有 "roman"（是 rom-no），原来落到默认无衬线 Arial，行宽比源宽 9.4%。
    "nimbusrom",
    # Bitstream Charter（LaTeX/老论文常见衬线体），原来也落到 Arial。
    "charter",
    "palatino",
    "century",
    "bookantiqua",
    "minion",
    # 统计公报常用西文字体 NEU-B3 / NEU-HZ：数字宽约 0.49 em，与 Times 接近；
    # 落到 Arial（0.556 em）会让中英混排行宽多出 10%–15%。
    "neub3",
    "neuhz",
)
_MONO_HINTS = (
    "mono",
    "courier",
    "consol",
    "code",
    "typewriter",
    "menlo",
    # URW 的 Courier 克隆（arXiv 代码块）。归一后是 `nimbusmonlregu`，里面没有 "mono"，
    # 原来落 Arial，等宽字用比例字体渲染，代码行短 20%。
    "nimbusmon",
)
_MATH_HINTS = (
    # Latin Modern / Computer Modern 数学（LMMathItalic10 / LMMathSymbols10 /
    # LMMathExtension10）：名字里含 `math`，若不先拦下来会落到下面的 Cambria Math，
    # 而它们的字宽其实按 Times 设计。EUFM（Euler Fraktur 花体）同理。
    ("lmmat", _DEFAULT_MATH_TEXT),
    ("eufm", _DEFAULT_MATH_TEXT),
    # TeX 正文数学：字宽按 Times 设计
    ("cmmi", _DEFAULT_MATH_TEXT),
    ("cmsy", _DEFAULT_MATH_TEXT),
    ("cmsl", _DEFAULT_MATH_TEXT),
    ("cmex", _DEFAULT_MATH_TEXT),
    ("mtmi", _DEFAULT_MATH_TEXT),
    ("mtsy", _DEFAULT_MATH_TEXT),
    # 通用数学字体名与 AMS/Adobe 私有符号
    ("math", _DEFAULT_MATH),
    ("msam", _DEFAULT_MATH),
    ("msbm", _DEFAULT_MATH),
    ("symbol", _DEFAULT_MATH),
)
_CJK_HINTS = (
    ("yahei", "Microsoft YaHei"),
    ("hei", "SimHei"),
    ("kai", "KaiTi"),
    ("fang", "FangSong"),
    ("song", "SimSun"),
    ("sun", "SimSun"),
    ("ming", "SimSun"),
    # 方正字库的英文型号名（FZBSK 报宋 / FZSSJW 书宋 / FZFSK 仿宋 / FZKTJW 楷体），
    # 名字里既没有拼音也没有中文，原来一律落到 Arial——中文靠 Word 的 fallback 兜，
    # 字形与字宽都不对。这两万多字符是中文报告类的主力正文字体。
    ("fzbsk", "SimSun"),
    ("fzssk", "SimSun"),
    ("fzssjw", "SimSun"),
    ("fzfs", "FangSong"),
    ("fzkt", "KaiTi"),
    ("fzht", "SimHei"),
    ("fzst", "SimSun"),
    # 方正兰亭黑（FZLTXHK/FZLTHK/FZLTZH）：微软雅黑的字形来源
    ("fzlt", "Microsoft YaHei"),
    # 中文名的字面（配合 `_repair_mojibake` 修好的 `宋体`/`黑体`/`仿宋_GB2312`）
    # 顺序要紧：`仿宋` 也含 `宋`、`微软雅黑` 也含 `黑`，更具体的必须在前。
    ("雅黑", "Microsoft YaHei"),
    ("楷", "KaiTi"),
    ("仿", "FangSong"),
    ("宋", "SimSun"),
    ("黑", "SimHei"),
)
_SUFFIX = re.compile(
    r"^(?:[a-z]{6}\+)?(.+?)(?:-(?:regular|bold|italic|oblique|light|medium|black))?$"
)


def _key(name: str) -> str:
    """`ABCDEF+Helvetica-Bold` → `helvetica`。"""
    stripped = name.strip()
    match = _SUFFIX.match(stripped.lower())
    base = match.group(1) if match else stripped.lower()
    base = base.split(",")[0]
    return re.sub(r"[^a-z0-9]", "", base)


def _has_cjk(name: str) -> bool:
    return any("\u4e00" <= char <= "\u9fff" for char in name)


def _repair_mojibake(name: str) -> str:
    """`å®ä½` → `宋体`。

    PDF 的字体名是 Latin-1 单字节编码，有些生成器把 UTF-8 字节直接塞进去，
    PyMuPDF 按 Latin-1 解出来就是乱码。这类名字里没有中文，会一路落到 Arial。
    """
    if _has_cjk(name):
        return name
    try:
        fixed = name.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return name
    return fixed if _has_cjk(fixed) else name


@lru_cache(maxsize=2048)
def map_font(name: str | None) -> str:
    """把 PDF 字体名映射到一个用户机器上几乎一定存在的字体。"""
    if not name:
        return _DEFAULT_SANS
    name = _repair_mojibake(name)
    if _has_cjk(name):
        for hint, target in _CJK_HINTS:
            if hint in name:
                return target
        return _DEFAULT_CJK
    key = _key(name)
    if not key:
        return _DEFAULT_SANS
    exact = _ALIASES.get(key)
    if exact:
        return exact
    # 中文拼音名（SimSun-GBK-EUC-H、STSong-Light、MSYH-Bold 等）
    for hint, target in _CJK_HINTS:
        if hint in key:
            return target
    # LaTeX 的 Computer Modern 与 TeX Gyre 系列：CMR/CMBX/CMTI 是衬线，CMSS 是无衬线。
    # 它们的名字里既没有 serif 也没有 roman，原来统一落到 Arial，行宽比源宽 9% 以上。
    # CMMI/CMSY 是数学符号，交给下面的 `_MATH_HINTS`。
    if key.startswith("texgyre"):
        return _DEFAULT_SANS if "heros" in key or "adventor" in key else _DEFAULT_SERIF
    if key.startswith(("cmr", "cmbx", "cmti", "cmss")):
        return _DEFAULT_SANS if key.startswith("cmss") else _DEFAULT_SERIF
    # LaTeX 默认衬线族：SFRM（roman）/ SFTI（italic）/ SFBX（bold）。原来落 Arial，
    # 行宽比源宽 8–12%（arXiv cs_ai_01 p1 的 85 行里 14 行 dw>+0.08，全是 SFRM1000）。
    if key.startswith(("sfrm", "sfti", "sfbx", "sfsl", "sfss", "sfcc", "sftt")):
        if key.startswith(("sfss",)):
            return _DEFAULT_SANS
        if key.startswith(("sftt",)):
            return _DEFAULT_MONO
        return _DEFAULT_SERIF
    # 方正字库的未知型号（FZ 前缀），按宋体兜底。落 Arial 的话中文只能靠 Word 的 fallback，
    # 字宽变成 0.92 em，整行短 7%（公共云实测 dw −0.073）。
    if key.startswith("fz"):
        return _DEFAULT_CJK
    for hint, target in _MATH_HINTS:
        if hint in key:
            return target
    for hint in _MONO_HINTS:
        if hint in key:
            return _DEFAULT_MONO
    for hint in _SERIF_HINTS:
        if hint in key:
            return _DEFAULT_SERIF
    return _DEFAULT_SANS


__all__: Sequence[str] = ("map_font",)
