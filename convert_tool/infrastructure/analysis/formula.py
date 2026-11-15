from __future__ import annotations

import re

_SYMBOL_LATEX = {
    "∑": r"\sum", "∫": r"\int", "√": r"\sqrt", "∂": r"\partial",
    "∞": r"\infty", "±": r"\pm", "≤": r"\leq", "≥": r"\geq",
    "∈": r"\in", "∉": r"\notin", "⊆": r"\subseteq", "⊇": r"\supseteq",
    "→": r"\to", "←": r"\leftarrow", "⇒": r"\Rightarrow",
    "⇔": r"\Leftrightarrow", "∇": r"\nabla", "∏": r"\prod",
    "⊗": r"\otimes", "≠": r"\neq", "≈": r"\approx", "≡": r"\equiv",
    "∝": r"\propto", "∠": r"\angle", "⊥": r"\perp",
    "α": r"\alpha", "β": r"\beta", "γ": r"\gamma", "δ": r"\delta",
    "ε": r"\epsilon", "θ": r"\theta", "λ": r"\lambda", "μ": r"\mu",
    "π": r"\pi", "σ": r"\sigma", "φ": r"\phi", "ω": r"\omega",
    "Γ": r"\Gamma", "Δ": r"\Delta", "Θ": r"\Theta", "Λ": r"\Lambda",
    "Π": r"\Pi", "Σ": r"\Sigma", "Φ": r"\Phi", "Ω": r"\Omega",
}

_SUPERSCRIPT_DIGITS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")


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
