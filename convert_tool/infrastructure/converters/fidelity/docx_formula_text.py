"""流式版式行内公式还原：ML 词法判定、行内公式 span 与段落 run 改写。

从 ``docx_layout_fidelity`` 拆出；对外仍由该模块门面 re-export。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from ..docx_session import commit_docx, load_docx
from ..xml_text import xml_safe

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查
    from docx.document import Document as DocumentObject


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _all_document_paragraphs(document: DocumentObject):
    """遍历正文和所有表格单元格内的段落（含嵌套表格）。"""
    from docx.text.paragraph import Paragraph

    for element in document.element.body.iter(f"{_W}p"):
        yield Paragraph(element, document)


# 正文段落常因夹着一个 ∂ / ∫ 符号被 looks_like_formula 命中，整段换成 OMML 后
# 英文叙述变成斜体公式字。出现两个以上非数学词汇的段落按正文处理，不做公式转换。
_PROSE_WORD = re.compile(r"[A-Za-z]{4,}")


_MATH_WORDS = frozenset(
    {
        "max",
        "min",
        "minmod",
        "sin",
        "cos",
        "tan",
        "sinh",
        "cosh",
        "tanh",
        "sech",
        "exp",
        "log",
        "lim",
        "det",
        "dim",
        "arg",
        "gcd",
        "mod",
        "where",
        "with",
        "and",
        "for",
        "all",
        "the",
        "if",
        "else",
    }
)


def _looks_like_prose(text: str) -> bool:
    """有 2 个以上正常英文词即视为叙述正文（供 OCR 候选行过滤：正文行不送 OCR）。"""
    words = [word for word in _PROSE_WORD.findall(text) if word.lower() not in _MATH_WORDS]
    return len(words) >= 2


# 正文段落里夹着的行内数学片段：锚点必须含数学符号、上下标或运算符，再向两侧
# 吃掉纯操作数/运算符 token，遇到英文单词立即停。宁可少拆，不能把叙述句拆坏。
_INLINE_MATH_SYMBOLS = frozenset("∑∫√∂∞±∓≤≥∈∉⊆⊇∀∃→←↔⇒⇔∇∏⊗≠≈≡∝∠⊥−·×÷∥⊤≃⪯≍≅∼≺≻⊕⊙′ˆ")


_INLINE_SUPER_SUB = frozenset("⁰¹²³⁴⁵⁶⁷⁸⁹₀₁₂₃₄₅₆₇₈₉")


_INLINE_MATH_OPERATOR = frozenset("=<>≤≥≠≈±∓")


_INLINE_ALLOWED_PUNCT = frozenset("()[]{}|+-*/=<>^_,.;:!?'~%")


_INLINE_MATH_WORDS = frozenset(
    {
        "sin",
        "cos",
        "tan",
        "cot",
        "sec",
        "csc",
        "sinh",
        "cosh",
        "tanh",
        "exp",
        "log",
        "ln",
        "lim",
        "max",
        "min",
        "sup",
        "inf",
        "det",
        "dim",
        "gcd",
        "arg",
        "mod",
        "deg",
        "ker",
        "rank",
        "trace",
        "diag",
        "dx",
        "dy",
        "dz",
        "dt",
        "const",
    }
)


def _has_prose_words(text: str) -> bool:
    """段落里是否含叙述性文字（英文单词或中文，排除数学函数名与符号词）。"""
    if any("\u4e00" <= char <= "\u9fff" for char in text):
        return True
    words = [
        word
        for word in re.findall(r"[A-Za-z]{2,}", text)
        if word.lower() not in _MATH_WORDS and word.lower() not in _INLINE_MATH_WORDS
    ]
    return bool(words)


def _is_inline_math_token(core: str, *, allow_mixed_identifiers: bool = False) -> str | None:
    """把空白分词后的 token 分类为 anchor / plain / None（非数学）。"""
    if not core or any("\u4e00" <= char <= "\u9fff" for char in core):
        return None
    if "://" in core or "www." in core.lower():
        return None
    for char in core:
        ascii_alnum = char.isascii() and char.isalnum()
        greek = "\u0370" <= char <= "\u03ff"
        variation = "\ufe00" <= char <= "\ufe0f"
        if not (
            ascii_alnum
            or greek
            or variation
            or char in _INLINE_MATH_SYMBOLS
            or char in _INLINE_SUPER_SUB
            or char in _INLINE_ALLOWED_PUNCT
        ):
            return None
    has_super = any(char in _INLINE_SUPER_SUB for char in core)
    has_symbol = any(char in _INLINE_MATH_SYMBOLS or "\u0370" <= char <= "\u03ff" for char in core)
    paired_bars = core.count("|") >= 2
    has_strong = has_super or has_symbol or paired_bars or any(char in "^_" for char in core)
    has_operator = any(char in _INLINE_MATH_OPERATOR for char in core)
    has_ratio = bool(
        re.search(
            r"[A-Za-z0-9\u0370-\u03ff)\]]\s*/\s*[A-Za-z0-9\u0370-\u03ff(\[{]",
            core,
        )
    )
    alpha_runs = re.findall(r"[A-Za-z]{2,}", core)
    unknown_words = [word for word in alpha_runs if word.lower() not in _INLINE_MATH_WORDS]
    # 固定版式数学论文里常见 `sRFr(UL)` 这类含括号的混合大小写标识符，
    # 既不是英文单词也没有运算符，但属于公式变量；仅在固定版式行内分支开启，
    # 流式叙述保持保守，避免把 `(GitHub)` 这类正文括号词误判公式。
    if (
        allow_mixed_identifiers
        and len(core) <= 24
        and any(bracket in core for bracket in "()[]")
        and any(
            len(word) >= 2
            and any(char.isupper() for char in word)
            and any(char.islower() for char in word)
            for word in alpha_runs
        )
    ):
        return "anchor"
    # 长英文单词绝不当作公式变量（除非该 token 本身带明确数学符号，如 mc^2）。
    if any(len(word) >= 3 for word in unknown_words) and not has_strong:
        return None
    if unknown_words and has_strong and any(len(word) >= 4 for word in unknown_words):
        return None
    if has_strong or has_operator or has_ratio:
        return "anchor"
    if re.fullmatch(r"[0-9()\[\]{}|+\-*/=<>^_,.;:!?'~%.]+", core):
        return "plain"
    if not alpha_runs or all(
        len(word) <= 1
        or word.lower() in _INLINE_MATH_WORDS
        or (
            len(word) == 2
            and word.lower() not in _INLINE_PROSE_REJECT_WORDS
            and word.lower() not in _SHORT_PROSE_FILLERS
        )
        for word in alpha_runs
    ):
        return "plain" if len(core) <= 16 else None
    return None


def _inline_math_spans(
    text: str, *, allow_mixed_identifiers: bool = False
) -> list[tuple[int, int]]:
    """在叙述段落里定位保守的行内数学片段区间 [(start, end)]。

    以含数学符号/上下标/运算符的 token 为锚点，仅合并紧邻的纯数学 token；
    前后被英文单词或句读截断。片段首尾不能是二目运算符，含 `=` 时两侧都要有操作数。
    固定版式转换可开启 `allow_mixed_identifiers`，把 `sRFr(UL)` 这类带括号的
    混合大小写数学标识符视作锚点；流式转换保持关闭避免误判正文括号词。
    """
    spans: list[tuple[int, int]] = []
    run: list[tuple[int, int, str]] = []
    run_anchor = False
    run_last_end = -1

    def flush() -> None:
        nonlocal run, run_anchor, run_last_end
        if run and run_anchor:
            start = run[0][0]
            end = run[-1][1]
            fragment = text[start:end].strip()
            if (
                2 <= len(fragment) <= 80
                and fragment[0] not in "=<>+*/"
                and fragment[-1] not in ("=<>+-*/")
            ):
                if "=" in fragment:
                    before, _, after = fragment.partition("=")
                    has_operand = re.compile(r"[A-Za-z0-9\u0370-\u03ff]")
                    if not has_operand.search(before) or not has_operand.search(after):
                        run, run_anchor, run_last_end = [], False, -1
                        return
                spans.append((start, end))
        run, run_anchor, run_last_end = [], False, -1

    # 中文没有空格，叙述里的公式直接与汉字/全角标点相连；先把这些字符当作
    # 天然分词边界，否则整句会被当成一个含中文的 token 丢掉行内公式。
    token_pattern = re.compile(
        r"[^\s\u3000-\u303f\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]+"
    )
    for match in token_pattern.finditer(text):
        raw = match.group()
        stripped = raw.strip(",.;:!?")
        if not stripped:
            flush()
            continue
        leading = len(raw) - len(raw.lstrip(",.;:!?"))
        trailing = len(raw) - len(raw.rstrip(",.;:!?"))
        core_start = match.start() + leading
        core_end = match.end() - trailing
        core = text[core_start:core_end]
        kind = _is_inline_math_token(core, allow_mixed_identifiers=allow_mixed_identifiers)
        if kind is None:
            flush()
            continue
        gap = text[run_last_end:core_start] if run_last_end >= 0 else " "
        # 尚未遇到数学锚点时，允许逗号分隔的纯变量链继续向后合并（如
        # `some h, Q ≥1` 里的 `h, Q ≥1`），直到遇到数学锚点或叙述词截断。
        comma_gap = bool(re.fullmatch(r",\s?", gap)) and not run_anchor
        if run and not ((gap.isspace() and len(gap) <= 2) or comma_gap):
            flush()
        run.append((core_start, core_end, kind))
        run_last_end = core_end
        run_anchor = run_anchor or kind == "anchor"
    flush()
    return spans


def _is_plain_run_paragraph(element) -> bool:
    """只含 pPr 与普通 w:r 的段落才允许重建行内公式，避免丢超链接/图片/换行。"""
    for child in element:
        if child.tag == f"{_W}pPr":
            continue
        if child.tag != f"{_W}r":
            return False
        if child.find(f".//{_W}drawing") is not None or child.find(f".//{_W}br") is not None:
            return False
    return True


def restore_formulas(docx_path: Path | DocumentObject) -> int:
    """把 PDF→DOCX 中疑似公式的纯文本段落原地转成可编辑 OMML。

    保守判定复用 `looks_like_formula`；失败时保留原文，不影响其他内容。
    表格单元格中的公式同样处理，不能只遍历 ``document.paragraphs``。
    夹着数学片段的英文叙述段不再整段转公式：只把保守定位的行内数学片段
    替换为行内 ``m:oMath``，周围正文保持普通 run。
    """
    from convert_tool.infrastructure.analysis.formula import looks_like_formula, to_latex

    from ..omml import latex_to_omml

    try:
        import docx  # noqa: F401 - 确认依赖存在
    except ImportError:  # pragma: no cover - 可选依赖
        return 0

    document, owned = load_docx(docx_path)
    converted = 0
    for paragraph in _all_document_paragraphs(document):
        text = paragraph.text.strip()
        if not text:
            continue
        has_chinese = any("\u4e00" <= char <= "\u9fff" for char in text)
        if not looks_like_formula(text) and not has_chinese:
            continue
        if _has_prose_words(text):
            if not _is_plain_run_paragraph(paragraph._p):
                continue
            replacements: list[tuple[int, int, str]] = []
            for start, end in _inline_math_spans(paragraph.text):
                fragment = paragraph.text[start:end].strip()
                # 中文叙述里的数字区间（如「3-5 天」）不能算公式，必须含字母/希腊字母。
                if has_chinese and not re.search(r"[A-Za-z\u0370-\u03ff]", fragment):
                    continue
                try:
                    latex = to_latex(fragment)
                    omath = latex_to_omml(latex)[0]
                except (ValueError, TypeError):
                    continue
                if not latex or not _visible_omml_text(omath):
                    continue
                replacements.append((start, end, latex))
            if not replacements:
                continue
            _rewrite_paragraph_with_formulas(paragraph, replacements)
            converted += len(replacements)
            continue
        try:
            omath = latex_to_omml(to_latex(text))
        except (ValueError, TypeError):
            continue
        element = paragraph._p
        for child in list(element):
            if child.tag != f"{_W}pPr":
                element.remove(child)
        element.append(omath)
        converted += 1
    if converted:
        commit_docx(document, docx_path, owned=owned)
    return converted


_INLINE_PROSE_WORD_RE = re.compile(r"(?:^|[\s(\[\]\)\}∞])([A-Za-z]{2,})(?=$|[\s.,;:\)\]\}])")


_INLINE_PROSE_REJECT_WORDS = {
    "and",
    "for",
    "with",
    "from",
    "if",
    "else",
    "all",
    "any",
    "also",
    "only",
    "more",
    "than",
    "respectively",
    "thus",
    "hence",
    "therefore",
    "we",
    "our",
    "their",
    "there",
    "here",
    "but",
    "so",
    "as",
    "at",
    "or",
    "not",
    "into",
    "onto",
    "over",
    "under",
    "after",
    "before",
    "between",
    "through",
    "during",
    "without",
    "within",
    "the",
    "is",
    "are",
    "was",
    "were",
    "be",
    "by",
    "of",
    "on",
    "in",
    "to",
    "would",
    "let",
    "set",
    "since",
    "one",
    "has",
    "have",
    "gives",
    "given",
    "then",
    "every",
    "holds",
    "where",
    "which",
    "when",
    "this",
    "that",
    "these",
    "those",
    "can",
    "may",
    "must",
    "such",
    "choose",
    "it",
    "its",
    "they",
    "them",
    "because",
    "each",
}


# 未列入拒绝表的常见两字母英文词，避免被当作短数学变量拼进公式片段。
_SHORT_PROSE_FILLERS = frozenset(
    {"an", "am", "do", "go", "he", "me", "my", "no", "up", "us", "oh", "ok", "pm"}
)


_M_TEXT = "{http://schemas.openxmlformats.org/officeDocument/2006/math}t"


def _formula_signature(text: str) -> str:
    """公式行签名：只保留 ASCII 字母数字并转小写（与公式保留率评测同口径）。"""
    return "".join(char for char in text if char.isascii() and char.isalnum()).lower()


def _bigrams(text: str) -> set[str]:
    if len(text) < 2:
        return set()
    return {text[index : index + 2] for index in range(len(text) - 1)}


def _bigram_coverage(needle: str, haystack: set[str]) -> float:
    grams = _bigrams(needle)
    if not grams:
        return 0.0
    return len(grams & haystack) / len(grams)


def _visible_omml_text(omath) -> str:
    return "".join(node.text or "" for node in omath.iter(_M_TEXT))


def _rewrite_paragraph_with_formulas(paragraph, replacements: list[tuple[int, int, str]]) -> None:
    """按 [(原文起, 原文止, latex)] 重建段落：正文留普通 run，公式片段插入行内 OMML。"""
    import copy

    from docx.oxml import OxmlElement

    from ..omml import latex_to_omml

    text = paragraph.text
    element = paragraph._p
    template_rpr = None
    for run in element.findall(f"{_W}r"):
        rpr = run.find(f"{_W}rPr")
        if rpr is not None:
            template_rpr = copy.deepcopy(rpr)
            break

    pieces: list[tuple[str, str]] = []
    cursor = 0
    for start, end, latex in replacements:
        if start > cursor:
            pieces.append(("text", text[cursor:start]))
        pieces.append(("omml", latex))
        cursor = end
    if cursor < len(text):
        pieces.append(("text", text[cursor:]))

    for child in list(element):
        if child.tag != f"{_W}pPr":
            element.remove(child)
    for kind, value in pieces:
        if kind == "text":
            if not value:
                continue
            run = OxmlElement("w:r")
            if template_rpr is not None:
                run.append(copy.deepcopy(template_rpr))
            node = OxmlElement("w:t")
            node.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            node.text = xml_safe(value)
            run.append(node)
            element.append(run)
        else:
            element.append(latex_to_omml(value)[0])
