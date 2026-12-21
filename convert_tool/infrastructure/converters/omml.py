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
_SANITIZE_SPACING = re.compile(r"(?<!\\)\\[,;!:>]|(?<!\\)\\ ")
_SANITIZE_SP = re.compile(r"\\sp(?![A-Za-z])\s*")
_SANITIZE_SB = re.compile(r"\\sb(?![A-Za-z])\s*")
_SANITIZE_STRUCTURAL = re.compile(r"\\(?:hline|hdashline)(?![A-Za-z])|\\cline\{[^{}]*\}")
# 删掉 \mathrm 等字体命令后会留下 {{min}} 这种「裸花括号套裸花括号」，子集解析器只认单层；
# 只折叠内部不含花括号与命令的最内层，`{\frac{1}{2}}` 这类正常结构不受影响。
_SANITIZE_NESTED_GROUP = re.compile(r"\{\s*\{([^{}\\]*)\}\s*\}")
_FRACTION_ALIASES = (("\\dfrac", "\\frac"), ("\\tfrac", "\\frac"), ("\\cfrac", "\\frac"))

_SUPPORTED_ENVIRONMENTS = {
    "array": ("", ""),
    "matrix": ("", ""),
    "pmatrix": ("(", ")"),
    "bmatrix": ("[", "]"),
    "Bmatrix": ("{", "}"),
    "vmatrix": ("|", "|"),
    "Vmatrix": ("‖", "‖"),
}

# OCR 后的 LaTeX 只允许出现解析器确实认识的命令；出现未知命令说明输出不可靠。
SUPPORTED_LATEX_COMMANDS = (
    frozenset(_COMMAND_UNICODE)
    | {"frac", "sqrt", "overset", "underset", "stackrel", "begin", "end", "hline"}
    | frozenset(_SUPPORTED_ENVIRONMENTS)
)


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
    text = _SANITIZE_STRUCTURAL.sub("", text)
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


_ENV_ANY = re.compile(r"\\(begin|end)\{([A-Za-z*]+)\}")
_BEGIN_ENV = re.compile(r"\\begin\{([A-Za-z*]+)\}")
_PLACEHOLDER = re.compile("\x00M(\\d+)\x00")
_ROW_GAP = re.compile(r"\s*\[[^\]]*\]")


def _match_env_end(latex: str, start: int, name: str) -> int | None:
    """从 `start` 开始找与环境匹配的 `\\end{name}` 起点（支持嵌套）。"""
    depth = 1
    for match in _ENV_ANY.finditer(latex, start):
        if match.group(2) != name:
            continue
        depth += 1 if match.group(1) == "begin" else -1
        if depth == 0:
            return match.start()
    return None


def _skip_array_spec(latex: str, index: int) -> int:
    """跳过 `array` 的可选列对齐说明 `{cc}` / `[t]{rl}`。"""
    while index < len(latex) and latex[index].isspace():
        index += 1
    if index < len(latex) and latex[index] == "[":
        end = latex.find("]", index)
        if end != -1:
            index = end + 1
    while index < len(latex) and latex[index].isspace():
        index += 1
    if index < len(latex) and latex[index] == "{":
        depth = 0
        while index < len(latex):
            if latex[index] == "{":
                depth += 1
            elif latex[index] == "}":
                depth -= 1
            index += 1
            if depth == 0:
                break
    return index


def _split_matrix(content: str) -> list[list[str]]:
    """按顶层 `\\\\` 拆行、`&` 拆列；括号/嵌套环境里的分隔符不动。"""
    rows: list[list[str]] = [[]]
    cell: list[str] = []
    index = 0
    depth = 0
    env_depth = 0
    while index < len(content):
        char = content[index]
        if char == "\\":
            env = _ENV_ANY.match(content, index)
            if env is not None:
                env_depth += 1 if env.group(1) == "begin" else -1
                cell.append(env.group(0))
                index = env.end()
                continue
            if index + 1 < len(content) and content[index + 1] == "\\":
                if depth == 0 and env_depth == 0:
                    rows[-1].append("".join(cell))
                    cell = []
                    rows.append([])
                    index += 2
                    gap = _ROW_GAP.match(content, index)
                    if gap is not None:
                        index = gap.end()
                    continue
                cell.append("\\\\")
                index += 2
                continue
            cell.append(char)
            index += 1
            if index < len(content):
                cell.append(content[index])
                index += 1
            continue
        if char == "{":
            depth += 1
        elif char == "}":
            depth = max(0, depth - 1)
        if char == "&" and depth == 0 and env_depth == 0:
            rows[-1].append("".join(cell))
            cell = []
            index += 1
            continue
        cell.append(char)
        index += 1
    rows[-1].append("".join(cell))
    if len(rows) > 1 and all(not part.strip() for part in rows[-1]):
        rows.pop()
    return [row for row in rows if any(part.strip() for part in row)] or [[""]]


def _matrix_nodes(env: str, content: str, env_nodes: list[list]) -> list:
    rows = _split_matrix(content)
    matrix = _m("m")
    for row in rows:
        row_node = _m("mr")
        for cell_text in row:
            cell_node = _m("e")
            stripped = cell_text.strip()
            if stripped:
                nested = _extract_environments(stripped, env_nodes)
                nodes, _ = _parse_sequence(_tokenize(nested), 0, env_nodes=env_nodes)
                cell_node.extend(nodes or [_run("")])
            else:
                cell_node.append(_run(""))
            row_node.append(cell_node)
        matrix.append(row_node)
    begin, end = _SUPPORTED_ENVIRONMENTS.get(env, ("", ""))
    if not begin and not end:
        return [matrix]
    delimiter = _m("d")
    props = _m("dPr")
    for tag, value in (("begChr", begin), ("endChr", end)):
        node = _m(tag)
        node.set(f"{{{_MATH_NS}}}val", value)
        props.append(node)
    body = _m("e")
    body.append(matrix)
    delimiter.extend((props, body))
    return [delimiter]


def _extract_environments(latex: str, env_nodes: list[list]) -> str:
    """把 matrix / array 环境替换成占位符，矩阵节点存入 `env_nodes`。"""
    out: list[str] = []
    index = 0
    while True:
        match = _BEGIN_ENV.search(latex, index)
        if match is None:
            out.append(latex[index:])
            break
        raw_env = match.group(1)
        env = raw_env.rstrip("*")
        if env not in _SUPPORTED_ENVIRONMENTS:
            out.append(latex[index : match.end()])
            index = match.end()
            continue
        end_at = _match_env_end(latex, match.end(), raw_env)
        if end_at is None:
            out.append(latex[index : match.end()])
            index = match.end()
            continue
        content_start = match.end()
        if env == "array":
            content_start = _skip_array_spec(latex, content_start)
        end_marker = f"\\end{{{raw_env}}}"
        content = latex[content_start:end_at]
        out.append(latex[index : match.start()])
        nodes = _matrix_nodes(env, content, env_nodes)
        out.append(f"\x00M{len(env_nodes)}\x00")
        env_nodes.append(nodes)
        index = end_at + len(end_marker)
    return "".join(out)


def _parse_group(tokens, index: int, env_nodes: list[list] | None = None) -> tuple[list, int]:
    if index < len(tokens) and tokens[index] == ("brace", "{"):
        nodes, index = _parse_sequence(tokens, index + 1, stop="}", env_nodes=env_nodes)
        return nodes or [_run("")], index
    if index >= len(tokens):
        return [_run("")], index
    kind, value = tokens[index]
    if kind in ("sup", "sub"):
        return [_run(value)], index + 1
    if kind == "command":
        return [_run(_COMMAND_UNICODE.get(value, value))], index + 1
    return [_run(value)], index + 1


def _script_body(value: str, env_nodes: list[list] | None = None) -> list:
    """上下标内容按子序列解析：`x_{\\mathrm{min}}` 里的命令也要映射成可见文本。"""
    if not value:
        return [_run("")]
    nodes, _ = _parse_sequence(_tokenize(value), 0, env_nodes=env_nodes)
    return nodes or [_run("")]


def _parse_sequence(
    tokens,
    index: int,
    stop: str | None = None,
    env_nodes: list[list] | None = None,
):
    nodes: list = []
    while index < len(tokens):
        kind, value = tokens[index]
        if kind == "brace" and value == stop:
            return nodes, index + 1
        if kind == "brace":
            index += 1
            continue
        if kind == "command" and value == "frac":
            numerator, index = _parse_group(tokens, index + 1, env_nodes)
            denominator, index = _parse_group(tokens, index, env_nodes)
            fraction = _m("f")
            num_node, den_node = _m("num"), _m("den")
            num_node.extend(numerator)
            den_node.extend(denominator)
            fraction.extend((num_node, den_node))
            nodes.append(fraction)
            continue
        if kind == "command" and value == "sqrt":
            body, index = _parse_group(tokens, index + 1, env_nodes)
            radical = _m("rad")
            degree, content = _m("deg"), _m("e")
            degree.extend([_run("")])
            content.extend(body)
            radical.extend((degree, content))
            nodes.append(radical)
            continue
        if kind == "command" and value in ("overset", "underset", "stackrel"):
            decor, index = _parse_group(tokens, index + 1, env_nodes)
            base, index = _parse_group(tokens, index, env_nodes)
            node = _m("limLow" if value == "underset" else "limUpp")
            body_node, limit_node = _m("e"), _m("lim")
            body_node.extend(base)
            limit_node.extend(decor)
            node.extend((body_node, limit_node))
            nodes.append(node)
            continue
        if kind == "command":
            nodes.append(_run(_COMMAND_UNICODE.get(value, value)))
            index += 1
            continue
        if kind in ("sup", "sub"):
            base = nodes.pop() if nodes else _run("")
            body = _script_body(value, env_nodes)
            script = _m("sSup" if kind == "sup" else "sSub")
            base_node = _m("e")
            base_node.extend(base if isinstance(base, list) else [base])
            script_node = _m("sup" if kind == "sup" else "sub")
            script_node.extend(body)
            script.extend((base_node, script_node))
            nodes.append(script)
            index += 1
            continue
        if kind == "plain" and env_nodes and "\x00M" in value:
            cursor = 0
            for match in _PLACEHOLDER.finditer(value):
                if match.start() > cursor:
                    nodes.append(_run(value[cursor : match.start()]))
                slot = int(match.group(1))
                if 0 <= slot < len(env_nodes):
                    nodes.extend(env_nodes[slot])
                cursor = match.end()
            if cursor < len(value):
                nodes.append(_run(value[cursor:]))
            index += 1
            continue
        nodes.append(_run(value))
        index += 1
    return nodes, index


def latex_to_omml(latex: str):
    """把 to_latex() 产出的子集转成 Word 可编辑的 OMML 公式元素。"""
    latex = sanitize_latex(latex)
    env_nodes: list[list] = []
    latex = _extract_environments(latex, env_nodes)
    omath_para = _m("oMathPara")
    omath = _m("oMath")
    nodes, _ = _parse_sequence(_tokenize(latex), 0, env_nodes=env_nodes)
    omath.extend(nodes or [_run(latex)])
    omath_para.append(omath)
    return omath_para


def latex_to_omml_inline(latex: str):
    """把行内 LaTeX 公式转成 Word 可编辑的 oMath 元素（不带段落包装）。"""
    return latex_to_omml(latex)[0]


def add_formula_paragraph(document, latex: str) -> None:
    paragraph = document.add_paragraph()
    paragraph._p.append(latex_to_omml(latex))
