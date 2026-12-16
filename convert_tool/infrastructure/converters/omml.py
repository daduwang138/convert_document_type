from __future__ import annotations

import re

from lxml import etree

_MATH_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"

_COMMAND_UNICODE = {
    "sum": "∑",
    "prod": "∏",
    "int": "∫",
    "sqrt": "√",
    "partial": "∂",
    "infty": "∞",
    "pm": "±",
    "mp": "∓",
    "times": "×",
    "cdot": "·",
    "div": "÷",
    "leq": "≤",
    "le": "≤",
    "geq": "≥",
    "ge": "≥",
    "neq": "≠",
    "ne": "≠",
    "approx": "≈",
    "equiv": "≡",
    "sim": "∼",
    "propto": "∝",
    "in": "∈",
    "notin": "∉",
    "subset": "⊂",
    "subseteq": "⊆",
    "supset": "⊃",
    "supseteq": "⊇",
    "cup": "∪",
    "cap": "∩",
    "emptyset": "∅",
    "varnothing": "∅",
    "forall": "∀",
    "exists": "∃",
    "to": "→",
    "rightarrow": "→",
    "leftarrow": "←",
    "leftrightarrow": "↔",
    "Rightarrow": "⇒",
    "Leftarrow": "⇐",
    "Leftrightarrow": "⇔",
    "mapsto": "↦",
    "ldots": "…",
    "cdots": "⋯",
    "vdots": "⋮",
    "ddots": "⋱",
    "nabla": "∇",
    "otimes": "⊗",
    "oplus": "⊕",
    "circ": "∘",
    "prime": "′",
    "hbar": "ℏ",
    "ell": "ℓ",
    "angle": "∠",
    "perp": "⊥",
    "parallel": "∥",
    "lbrace": "{",
    "rbrace": "}",
    "langle": "⟨",
    "rangle": "⟩",
    "lfloor": "⌊",
    "rfloor": "⌋",
    "lceil": "⌈",
    "rceil": "⌉",
    "vert": "|",
    "mid": "|",
    "Vert": "‖",
    "slash": "/",
    "backslash": "\\",
    "implies": "⟹",
    "iff": "⟺",
    "longrightarrow": "⟶",
    "longleftarrow": "⟵",
    "longleftrightarrow": "⟷",
    "downarrow": "↓",
    "uparrow": "↑",
    "bigcup": "⋃",
    "bigcap": "⋂",
    "bigoplus": "⨁",
    "bigotimes": "⨂",
    "bigvee": "⋁",
    "bigwedge": "⋀",
    "setminus": "∖",
    "dagger": "†",
    "ddagger": "‡",
    "Upsilon": "Υ",
    "ast": "∗",
    "star": "⋆",
    "bullet": "•",
    "triangle": "△",
    "square": "□",
    "doteq": "≐",
    "lesssim": "≲",
    "gtrsim": "≳",
    "ll": "≪",
    "gg": "≫",
    "ni": "∋",
    # 常见算子名：手写解析器按字面文本输出，列入此处可让 OCR 结果通过命令白名单。
    "sin": "sin",
    "cos": "cos",
    "tan": "tan",
    "cot": "cot",
    "sec": "sec",
    "csc": "csc",
    "sinh": "sinh",
    "cosh": "cosh",
    "tanh": "tanh",
    "exp": "exp",
    "log": "log",
    "ln": "ln",
    "max": "max",
    "min": "min",
    "lim": "lim",
    "sup": "sup",
    "inf": "inf",
    "det": "det",
    "dim": "dim",
    "deg": "deg",
    "arg": "arg",
    "gcd": "gcd",
    "mod": "mod",
    "bmod": "mod",
    "alpha": "α",
    "beta": "β",
    "gamma": "γ",
    "delta": "δ",
    "epsilon": "ε",
    "varepsilon": "ε",
    "zeta": "ζ",
    "eta": "η",
    "theta": "θ",
    "vartheta": "ϑ",
    "iota": "ι",
    "kappa": "κ",
    "lambda": "λ",
    "mu": "μ",
    "nu": "ν",
    "xi": "ξ",
    "pi": "π",
    "rho": "ρ",
    "sigma": "σ",
    "tau": "τ",
    "upsilon": "υ",
    "phi": "φ",
    "varphi": "φ",
    "chi": "χ",
    "psi": "ψ",
    "omega": "ω",
    "Gamma": "Γ",
    "Delta": "Δ",
    "Theta": "Θ",
    "Lambda": "Λ",
    "Xi": "Ξ",
    "Pi": "Π",
    "Sigma": "Σ",
    "Phi": "Φ",
    "Psi": "Ψ",
    "Omega": "Ω",
}

# OCR（pix2tex 等）返回的 LaTeX 常带样式/定界符命令，手写子集解析器不识别它们，
# 不清理就会以 "textstyle"、"left" 之类的字面文本混进公式。
_SANITIZE_LEFT_RIGHT_DOT = re.compile(r"\\(?:left|right)\.")
_SANITIZE_COMMANDS = re.compile(
    r"\\(?:textstyle|displaystyle|scriptstyle|scriptscriptstyle|left|right|limits|nolimits"
    r"|big|Big|bigg|Bigg|bigl|bigr|Bigl|Bigr|biggl|biggr|Biggl|Biggr|quad|qquad)(?![A-Za-z])"
)
_SANITIZE_FONT_COMMANDS = re.compile(
    r"\\(?:mathrm|mathbf|mathit|mathsf|mathtt|mathcal|mathbb|mathfrak|mathscr|text|textrm"
    r"|textbf|textit|operatorname|boldsymbol|bm|overline|underline|widehat|widetilde|bf|it"
    r"|rm|sf|tt|cal|mit|sl|tiny|scriptsize|footnotesize|small|normalsize|large|Large|LARGE"
    r"|huge|Huge|nonumber)(?![A-Za-z])"
)
# 重音标记（\hat{x} / \bar{x} / \vec{x}）：删掉命令后保留花括号内的内容。
# 结构性标记（\overset / \stackrel / \overbrace 等）不在此列——展开会改变公式语义，
# 宁可让 OCR 结果被命令白名单拒绝。
_SANITIZE_DECORATION_COMMANDS = re.compile(
    r"\\(?:hat|tilde|bar|vec|dot|ddot|check|breve|acute|grave|mathring)(?![A-Za-z])"
)
_SANITIZE_SPACING = re.compile(r"\\[,;!:>]|\\ ")
_SANITIZE_SP = re.compile(r"\\sp(?![A-Za-z])\s*")
_SANITIZE_SB = re.compile(r"\\sb(?![A-Za-z])\s*")
# 删掉 \mathrm 等字体命令后会留下 {{min}} 这种「裸花括号套裸花括号」，子集解析器只认单层；
# 只折叠内部不含花括号与命令的最内层，`{\frac{1}{2}}` 这类正常结构不受影响。
_SANITIZE_NESTED_GROUP = re.compile(r"\{\s*\{([^{}\\]*)\}\s*\}")
_FRACTION_ALIASES = (("\\dfrac", "\\frac"), ("\\tfrac", "\\frac"), ("\\cfrac", "\\frac"))

# OCR 后的 LaTeX 只允许出现解析器确实认识的命令；出现未知命令说明输出不可靠。
SUPPORTED_LATEX_COMMANDS = frozenset(_COMMAND_UNICODE) | {"frac", "sqrt"}


def sanitize_latex(latex: str) -> str:
    """清理样式 / 定界符 / 间距命令，并把分数别名归一为 `\\frac`。"""
    text = latex.strip().replace("$", "").replace("\n", " ")
    text = text.replace("\\operatorname*", "\\operatorname")
    text = text.replace("\\{", "\\lbrace ").replace("\\}", "\\rbrace ")
    text = text.replace("~", " ")
    for alias, canonical in _FRACTION_ALIASES:
        text = text.replace(alias, canonical)
    text = _SANITIZE_LEFT_RIGHT_DOT.sub("", text)
    text = _SANITIZE_COMMANDS.sub("", text)
    text = _SANITIZE_FONT_COMMANDS.sub("", text)
    text = _SANITIZE_DECORATION_COMMANDS.sub("", text)
    text = _SANITIZE_SPACING.sub("", text)
    # pix2tex 常用 plain TeX 写法 \sp{r} / \sb{i,j} 表示上下标。
    text = _SANITIZE_SP.sub("^", text)
    text = _SANITIZE_SB.sub("_", text)
    while True:
        collapsed = _SANITIZE_NESTED_GROUP.sub(r"{\1}", text)
        if collapsed == text:
            break
        text = collapsed
    return re.sub(r"\s+", " ", text).strip()


_TOKEN = re.compile(
    r"\\([A-Za-z]+)"
    r"|\^\{([^{}]*)\}|\^(\S)"
    r"|_\{([^{}]*)\}|_(\S)"
    r"|([{}])"
    r"|([^\\{}^_]+)"
)


def _m(tag: str):
    return etree.Element(f"{{{_MATH_NS}}}{tag}")


def _run(text: str):
    node = _m("r")
    content = _m("t")
    content.text = text
    node.append(content)
    return node


def _tokenize(latex: str) -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    for match in _TOKEN.finditer(latex):
        command, sup_group, sup_single, sub_group, sub_single, brace, plain = match.groups()
        if command:
            tokens.append(("command", command))
        elif sup_group is not None or sup_single is not None:
            tokens.append(("sup", sup_group if sup_group is not None else sup_single))
        elif sub_group is not None or sub_single is not None:
            tokens.append(("sub", sub_group if sub_group is not None else sub_single))
        elif brace:
            tokens.append(("brace", brace))
        elif plain:
            tokens.append(("plain", plain))
    return tokens


def _parse_group(tokens, index: int) -> tuple[list, int]:
    if index < len(tokens) and tokens[index] == ("brace", "{"):
        nodes, index = _parse_sequence(tokens, index + 1, stop="}")
        return nodes or [_run("")], index
    if index >= len(tokens):
        return [_run("")], index
    kind, value = tokens[index]
    if kind in ("sup", "sub"):
        return [_run(value)], index + 1
    if kind == "command":
        return [_run(_COMMAND_UNICODE.get(value, value))], index + 1
    return [_run(value)], index + 1


def _script_body(value: str) -> list:
    """上下标内容按子序列解析：`x_{\\mathrm{min}}` 里的命令也要映射成可见文本。"""
    if not value:
        return [_run("")]
    nodes, _ = _parse_sequence(_tokenize(value), 0)
    return nodes or [_run("")]


def _parse_sequence(tokens, index: int, stop: str | None = None):
    nodes: list = []
    while index < len(tokens):
        kind, value = tokens[index]
        if kind == "brace" and value == stop:
            return nodes, index + 1
        if kind == "brace":
            index += 1
            continue
        if kind == "command" and value == "frac":
            numerator, index = _parse_group(tokens, index + 1)
            denominator, index = _parse_group(tokens, index)
            fraction = _m("f")
            num_node, den_node = _m("num"), _m("den")
            num_node.extend(numerator)
            den_node.extend(denominator)
            fraction.extend((num_node, den_node))
            nodes.append(fraction)
            continue
        if kind == "command" and value == "sqrt":
            body, index = _parse_group(tokens, index + 1)
            radical = _m("rad")
            degree, content = _m("deg"), _m("e")
            degree.extend([_run("")])
            content.extend(body)
            radical.extend((degree, content))
            nodes.append(radical)
            continue
        if kind == "command":
            nodes.append(_run(_COMMAND_UNICODE.get(value, value)))
            index += 1
            continue
        if kind in ("sup", "sub"):
            base = nodes.pop() if nodes else _run("")
            body = _script_body(value)
            script = _m("sSup" if kind == "sup" else "sSub")
            base_node = _m("e")
            base_node.extend(base if isinstance(base, list) else [base])
            script_node = _m("sup" if kind == "sup" else "sub")
            script_node.extend(body)
            script.extend((base_node, script_node))
            nodes.append(script)
            index += 1
            continue
        nodes.append(_run(value))
        index += 1
    return nodes, index


def latex_to_omml(latex: str):
    """把 to_latex() 产出的子集转成 Word 可编辑的 OMML 公式元素。"""
    latex = sanitize_latex(latex)
    omath_para = _m("oMathPara")
    omath = _m("oMath")
    nodes, _ = _parse_sequence(_tokenize(latex), 0)
    omath.extend(nodes or [_run(latex)])
    omath_para.append(omath)
    return omath_para


def add_formula_paragraph(document, latex: str) -> None:
    paragraph = document.add_paragraph()
    paragraph._p.append(latex_to_omml(latex))
