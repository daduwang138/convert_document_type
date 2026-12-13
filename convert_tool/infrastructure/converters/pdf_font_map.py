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

_DEFAULT_SANS = "Arial"
_DEFAULT_SERIF = "Times New Roman"
_DEFAULT_MONO = "Courier New"
_DEFAULT_MATH = "Cambria Math"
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
    # 数学 / 符号
    "cmmi": _DEFAULT_MATH,
    "cmsy": _DEFAULT_MATH,
    "msam": _DEFAULT_MATH,
    "msbm": _DEFAULT_MATH,
    "stix": _DEFAULT_MATH,
    "stixmath": _DEFAULT_MATH,
    "symbol": _DEFAULT_MATH,
    "wingdings": "Segoe UI Symbol",
    "dejavusans": "Arial",
    "dejavuserif": "Times New Roman",
}

_SERIF_HINTS = ("times", "serif", "roman", "garamond", "georgia", "baskerville", "book")
_MONO_HINTS = ("mono", "courier", "consol", "code", "typewriter", "menlo")
_MATH_HINTS = ("math", "cmmi", "cmsy", "cmsl", "msam", "msbm", "symbol", "mtmi", "mtsy")
_CJK_HINTS = (
    ("yahei", "Microsoft YaHei"),
    ("hei", "SimHei"),
    ("kai", "KaiTi"),
    ("fang", "FangSong"),
    ("song", "SimSun"),
    ("sun", "SimSun"),
    ("ming", "SimSun"),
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


def map_font(name: str | None) -> str:
    """把 PDF 字体名映射到一个用户机器上几乎一定存在的字体。"""
    if not name:
        return _DEFAULT_SANS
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
    for hint in _MATH_HINTS:
        if hint in key:
            return _DEFAULT_MATH
    for hint in _MONO_HINTS:
        if hint in key:
            return _DEFAULT_MONO
    for hint in _SERIF_HINTS:
        if hint in key:
            return _DEFAULT_SERIF
    return _DEFAULT_SANS


__all__: Sequence[str] = ("map_font",)
