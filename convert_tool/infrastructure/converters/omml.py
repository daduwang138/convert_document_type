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
    "leq": "≤",
    "geq": "≥",
    "neq": "≠",
    "approx": "≈",
    "equiv": "≡",
    "propto": "∝",
    "in": "∈",
    "notin": "∉",
    "subseteq": "⊆",
    "supseteq": "⊇",
    "to": "→",
    "leftarrow": "←",
    "Rightarrow": "⇒",
    "Leftrightarrow": "⇔",
    "nabla": "∇",
    "otimes": "⊗",
    "angle": "∠",
    "perp": "⊥",
    "alpha": "α",
    "beta": "β",
    "gamma": "γ",
    "delta": "δ",
    "epsilon": "ε",
    "theta": "θ",
    "lambda": "λ",
    "mu": "μ",
    "pi": "π",
    "sigma": "σ",
    "phi": "φ",
    "omega": "ω",
    "Gamma": "Γ",
    "Delta": "Δ",
    "Theta": "Θ",
    "Lambda": "Λ",
    "Pi": "Π",
    "Sigma": "Σ",
    "Phi": "Φ",
    "Omega": "Ω",
}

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
            body = [_run(value)] if value else [_run("")]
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
    omath_para = _m("oMathPara")
    omath = _m("oMath")
    nodes, _ = _parse_sequence(_tokenize(latex), 0)
    omath.extend(nodes or [_run(latex)])
    omath_para.append(omath)
    return omath_para


def add_formula_paragraph(document, latex: str) -> None:
    paragraph = document.add_paragraph()
    paragraph._p.append(latex_to_omml(latex))
