from __future__ import annotations

import re

_SYMBOL_LATEX = {
    "∑": r"\sum",
    "∫": r"\int",
    "√": r"\sqrt",
    "∂": r"\partial",
    "∞": r"\infty",
    "±": r"\pm",
    "≤": r"\leq",
    "≥": r"\geq",
    "∈": r"\in",
    "∉": r"\notin",
    "⊆": r"\subseteq",
    "⊇": r"\supseteq",
    "→": r"\to",
    "←": r"\leftarrow",
    "⇒": r"\Rightarrow",
    "⇔": r"\Leftrightarrow",
    "∇": r"\nabla",
    "∏": r"\prod",
    "⊗": r"\otimes",
    "≠": r"\neq",
    "≈": r"\approx",
    "≡": r"\equiv",
    "∝": r"\propto",
    "∠": r"\angle",
    "⊥": r"\perp",
    "α": r"\alpha",
    "β": r"\beta",
    "γ": r"\gamma",
    "δ": r"\delta",
    "ε": r"\epsilon",
    "θ": r"\theta",
    "λ": r"\lambda",
    "μ": r"\mu",
    "π": r"\pi",
    "σ": r"\sigma",
    "φ": r"\phi",
    "ω": r"\omega",
    "Γ": r"\Gamma",
    "Δ": r"\Delta",
    "Θ": r"\Theta",
    "Λ": r"\Lambda",
    "Π": r"\Pi",
    "Σ": r"\Sigma",
    "Φ": r"\Phi",
    "Ω": r"\Omega",
}

_SUPERSCRIPT_DIGITS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")

_MATH_SYMBOLS = frozenset("∑∫√∂∞±≤≥∈∉⊆⊇∀∃→←↔⇒⇔∇∏⊗≠≈≡∝∠⊥ΓΔΘΛΠΣΦΩαβγδεθλμπσφω")
_STRONG_STRUCTURAL = frozenset("^_")

# TeX / 数学字体族：Computer Modern、Latin Modern Math、STIX、AMS、Adobe Symbol 等。
# PDF 文本层里公式行的主要线索：数学字体字符占比高（正文偶尔夹一个数学字母不触发）。
MATH_FONT_HINTS = (
    "cmmi",
    "cmsy",
    "cmex",
    "cmbsy",
    "lmmath",
    "lmsy",
    "lmext",
    "stix",
    "math",
    "symbol",
    "mtmi",
    "mtsy",
    "mt extra",
    "msbm",
    "eufm",
    "sfim",
    "sfti",
    "txsy",
)
MATH_FONT_RATIO = 0.35


def math_font_ratio(spans: list[dict]) -> float:
    """行内数学字体字符占非空白字符的比例。"""
    total = 0
    math_chars = 0
    for span in spans:
        text = str(span.get("text", "")).strip()
        if not text:
            continue
        total += len(text)
        font = str(span.get("font", "")).lower()
        if any(hint in font for hint in MATH_FONT_HINTS):
            math_chars += len(text)
    return math_chars / total if total else 0.0


def is_formula_line(text: str, font_ratio: float = 0.0) -> bool:
    """PDF 文本层的候选公式行：数学字体占比高，或复用 `looks_like_formula`。"""
    if len(text.strip()) < 2 or any("\u4e00" <= char <= "\u9fff" for char in text):
        return False
    if font_ratio >= MATH_FONT_RATIO:
        return True
    return looks_like_formula(text)


def looks_like_formula(text: str) -> bool:
    """保守判定疑似公式：含数学符号 + 上下标/分式结构，且不含中文说明文字。

    txt→docx 会把命中行转成 OMML 公式对象，因此宁可漏判也不能把普通
    说明句、URL 或代码行误判，否则原本可编辑的文本会丢失。
    """
    compact = "".join(text.split())
    if not compact or len(compact) > 200:
        return False
    if any("\u4e00" <= char <= "\u9fff" for char in compact):
        return False
    symbols = sum(1 for char in compact if char in _MATH_SYMBOLS)
    if symbols == 0:
        return False
    strong = any(char in compact for char in _STRONG_STRUCTURAL) or any(
        "\u2070" <= char <= "\u209f" for char in compact
    )
    if strong or "/" in compact:
        return True
    # 无显式上下标/分式时，要求符号密集且含等号，覆盖「∑∫ α² + β² = γ²」
    return symbols >= 3 and "=" in compact


def to_latex(text: str) -> str:
    """把疑似公式的纯文本启发式转成 LaTeX 片段，供人工校对参考。

    只做符号映射、上下标与简单分数的结构转换，不声称是公式识别模型。
    """
    compact = " ".join(text.split())
    if not compact:
        return ""
    for char, latex in _SYMBOL_LATEX.items():
        compact = compact.replace(char, f" {latex} ")
    compact = re.sub(r"\^\s*([A-Za-z0-9+\-()]+)", r"^{\1}", compact)
    compact = re.sub(r"_\s*([A-Za-z0-9]+)", r"_{\1}", compact)
    compact = re.sub(
        r"[⁰¹²³⁴⁵⁶⁷⁸⁹]+",
        lambda m: "^{" + m.group().translate(_SUPERSCRIPT_DIGITS) + "}",
        compact,
    )
    compact = re.sub(
        r"\b([A-Za-z0-9]+)\s*/\s*([A-Za-z0-9]+)\b",
        r"\\frac{\1}{\2}",
        compact,
    )
    compact = re.sub(r"\s+", " ", compact).strip()
    return re.sub(r"\s+([_^{])", r"\1", compact)
