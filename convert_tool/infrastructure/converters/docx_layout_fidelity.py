"""pdf → docx 之后的阅读顺序与图片位置修复。

pdf2docx 对两类版面会「排版跑」：
* 双栏：把同一 y 行的左右栏文字合并成一个段落，阅读顺序变成「左1右1左2右2」；
* 浮动图：把图片统一推到正文末尾，丢失图文环绕的相对位置。

这里只在**安全条件**下修复（纯文本双栏 / 单图 + 文本），有表格、多图等复杂
结构时跳过，避免误伤。修复依据来自源 PDF 的坐标与 `reading_order.order_blocks`。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from .docx_session import commit_docx, load_docx
from .xml_text import xml_safe

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查
    from docx.document import Document as DocumentObject

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

# 标题拆分判定：必须相对本段正文字号，否则「大字号公文」会把正文全拆成居中标题。
_TITLE_MIN_PT = 12.0
_TITLE_RATIO = 1.5
_TITLE_MAX_CHARS = 40


def _pdf_lines(source: Path):
    """用阅读顺序模块取源 PDF 的有序文本行（仅第一页）。"""
    import pymupdf

    from .reading_order import order_blocks

    document = pymupdf.open(str(source))
    try:
        if not document:
            return []
        page = document[0]
        blocks = []
        for block in page.get_text("dict")["blocks"]:
            for line in block.get("lines", []):
                text = "".join(span["text"] for span in line["spans"]).strip()
                if text:
                    blocks.append({"bbox": line["bbox"], "text": text, "type": 0})
        return [str(item["text"]) for item in order_blocks(blocks)]
    finally:
        document.close()


def _pdf_image_overlap(source: Path) -> tuple[tuple[float, float, float, float], list[str]] | None:
    """取第一页唯一图片的矩形及与其垂直重叠的文本行。"""
    import pymupdf

    document = pymupdf.open(str(source))
    try:
        if not document:
            return None
        page = document[0]
        images = [
            tuple(image["bbox"]) for image in page.get_text("dict")["blocks"] if image["type"] == 1
        ]
        if len(images) != 1:
            return None
        rect = images[0]
        overlapping = [
            "".join(span["text"] for span in line["spans"]).strip()
            for block in page.get_text("dict")["blocks"]
            for line in block.get("lines", [])
            if line["spans"] and not (line["bbox"][3] < rect[1] or line["bbox"][1] > rect[3])
        ]
        overlapping = [text for text in overlapping if text]
        return rect, overlapping
    finally:
        document.close()


def restore_reading_order(docx_path: Path | DocumentObject, source_pdf: Path) -> int:
    """按源 PDF 阅读顺序重排纯文本双栏 DOCX，返回重排段落数。

    仅在 DOCX 无表格、无图片且源 PDF 行序与当前段落序不同时生效。
    `docx_path` 可以是路径，也可以是 FidelityChain 共享的已打开 Document。
    """
    try:
        import docx  # noqa: F401 - 确认依赖存在
    except ImportError:  # pragma: no cover - 可选依赖
        return 0

    expected = _pdf_lines(source_pdf)
    if len(expected) < 4:
        return 0
    document, owned = load_docx(docx_path)
    if document.tables or document.inline_shapes:
        return 0
    paragraphs = [paragraph for paragraph in document.paragraphs if paragraph.text.strip()]
    current = [paragraph.text.strip() for paragraph in paragraphs]
    if current == expected:
        return 0

    # 拆分合并段落：把每个 DOCX 段落拆解为若干个源 PDF 行（按出现顺序）。
    rebuilt: list[str] = []
    for text in current:
        pieces = [line for line in expected if line in text]
        if pieces:
            # 按在段落中的位置排序，避免长行包含短行时顺序错乱。
            pieces.sort(key=lambda line: text.index(line))
            remainder = text
            for piece in pieces:
                remainder = remainder.replace(piece, "", 1).strip()
            if remainder and remainder not in pieces:
                pieces.append(remainder)
            rebuilt.extend(pieces)
        else:
            rebuilt.append(text)
    if sorted(rebuilt) != sorted(expected):
        return 0  # 内容对不上，放弃重排以免丢字
    ordered = [line for line in expected if line in rebuilt]
    if len(ordered) != len(expected):
        return 0
    # 重写段落文本：复用原段落节点，逐段替换其 run。
    for paragraph in paragraphs:
        parent = paragraph._p.getparent()
        if parent is not None:
            parent.remove(paragraph._p)
    body = document.element.body
    for index, text in enumerate(ordered):
        if index < len(paragraphs):
            node = paragraphs[index]._p
            node.tail = None
            for run in node.findall(f"{_W}r"):
                node.remove(run)
            from docx.oxml import OxmlElement

            run = OxmlElement("w:r")
            t = OxmlElement("w:t")
            t.text = xml_safe(text)
            run.append(t)
            node.append(run)
            body.insert(index, node)
        else:
            from docx.oxml import OxmlElement

            node = OxmlElement("w:p")
            run = OxmlElement("w:r")
            t = OxmlElement("w:t")
            t.text = xml_safe(text)
            run.append(t)
            node.append(run)
            body.insert(index, node)
    commit_docx(document, docx_path, owned=owned)
    return len(ordered)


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

    from .omml import latex_to_omml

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


# 固定版式把每个文本行装进文本框，直接对整篇做公式转换会把含公式的英文叙述
# 一起变成公式字，历史上曾造成公式错位。这里只对「边界清晰的纯公式文本框」
# 做 OMML 替换：必须位于文本框内、通过 looks_like_formula、长度受限、且不含
# 明显叙述性英文词。保留 pPr（行距/缩进）可让固定版式的文本框位置不变。
_FIXED_FORMULA_MAX_CHARS = 80
_FIXED_FORMULA_PROSE = re.compile(
    r"\b(?:let|set|since|one|has|have|gives|given|then|every|holds|is|are|was|"
    r"were|be|by|of|on|in|to|would|figure|table|proof|section|where|which|when|"
    r"this|that|these|those|can|may|must|such)\b",
    re.IGNORECASE,
)
# 源 PDF 签名匹配会把固定版式丢失的数学字体身份找回来，覆盖面变大，必须额外
# 拦住 and/for/with 这类连接词，避免把「公式 + 一句英文」整行变成公式对象。
# 只把两侧是空白/行首行尾（或标点）的词当连接词：`e^{-at}`、`e^{-as/2}` 里藏在
# 数学表达式中的 at/as 不是英文叙述，不能被 \b 误伤。
_FIXED_FORMULA_SOURCE_PROSE = re.compile(
    r"(?:^|(?<=[\s(\[]))(?:and|for|with|from|if|else|all|any|also|only|more|than|"
    r"respectively|thus|hence|therefore|we|our|their|there|here|but|so|as|at|or|"
    r"not|into|onto|over|under|after|before|between|through|during|without|within)"
    r"(?=$|[\s.,;:)\]])",
    re.IGNORECASE,
)


def _paragraph_math_font_ratio(element) -> float:
    """固定版式段落的数学字体字符占比（固定版式保留源 PDF 的 run 字体）。"""
    from convert_tool.infrastructure.analysis.formula import MATH_FONT_HINTS

    total = 0
    math_chars = 0
    for run in element.iter(f"{_W}r"):
        text = "".join(node.text or "" for node in run.iter(f"{_W}t")).strip()
        if not text:
            continue
        total += len(text)
        rpr = run.find(f"{_W}rPr")
        font = ""
        if rpr is not None:
            fonts = rpr.find(f"{_W}rFonts")
            if fonts is not None:
                font = " ".join(str(value) for value in fonts.attrib.values()).lower()
        if any(hint in font for hint in MATH_FONT_HINTS):
            math_chars += len(text)
    return math_chars / total if total else 0.0


def _fixed_formula_shape_ok(text: str, *, strict: bool = False) -> bool:
    """固定版式公式候选的文本形态：长度、叙述词、纯文本边界。"""
    if (
        not text
        or len(text) > _FIXED_FORMULA_MAX_CHARS
        or any("\u4e00" <= char <= "\u9fff" for char in text)
        or _looks_like_prose(text)
        or _FIXED_FORMULA_PROSE.search(text)
    ):
        return False
    return not (strict and _FIXED_FORMULA_SOURCE_PROSE.search(text))


def _fixed_formula_candidate(text: str, ratio: float, *, source: bool = False) -> bool:
    from convert_tool.infrastructure.analysis.formula import is_formula_line

    if not _fixed_formula_shape_ok(text, strict=source) or not is_formula_line(text, ratio):
        return False
    return not source or len(_formula_signature(text)) >= 4


def _compact_formula_key(text: str) -> str:
    return "".join(text.split())


def _block_overlapping_line_spans(
    page_lines: list[tuple],
    blocked_raw: dict[int, set[int]],
    line_index: int,
    other_box: tuple[float, ...],
) -> bool:
    spans = page_lines[line_index][1]
    if not all(span.get("bbox") for span in spans):
        return False
    offset = 0
    target = blocked_raw.setdefault(line_index, set())
    for span in spans:
        span_text = str(span.get("text", ""))
        span_box = tuple(float(value) for value in span["bbox"])
        span_overlap = min(span_box[2], other_box[2]) - max(span_box[0], other_box[0])
        if span_overlap > 0.5:
            target.update(range(offset, offset + len(span_text)))
        offset += len(span_text)
    return True


def _pdf_formula_line_evidence(
    source_pdf: Path,
    cached_blocks: dict[int, list[dict]] | None = None,
) -> tuple[set[str], dict[str, tuple[bool, ...]], dict[str, tuple[bool, ...]]]:
    """源 PDF 行证据：纯公式签名集合 + 逐字符「是否数学字体」掩码 + 局部遮挡掩码。

    同一遍扫描同时服务三件事：
    1. `keys`：纯公式行（长度 ≤80、ASCII 签名 ≥4、无叙述/连接词），用于
       固定版式整行公式识别；
    2. `inline_masks`：所有含数学字体字符的行 → 每个字符是否数学字体，用于
       固定版式正文行内公式片段（只转换源 PDF 明确是数学字体的片段）；
    3. `inline_blocked`：长正文行某几个字符被同排微小上下标行覆盖时只挡住
       对应字符所在片段，其余行内公式仍可安全转换（短碎片/整行碎片仍整行跳过）。
    """
    from convert_tool.infrastructure.analysis.formula import (
        MATH_FONT_HINTS,
        math_font_ratio,
    )
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    keys: set[str] = set()
    inline_masks: dict[str, tuple[bool, ...]] = {}
    inline_blocked: dict[str, tuple[bool, ...]] = {}
    document = None
    if cached_blocks is not None:
        page_block_iter = (cached_blocks[index] for index in sorted(cached_blocks))
    else:
        try:
            document = load_pymupdf().open(str(source_pdf))
        except Exception:  # noqa: BLE001 - 源 PDF 打不开时退回 DOCX 自身线索
            return keys, inline_masks, inline_blocked
        page_block_iter = (page.get_text("dict").get("blocks", []) for page in document)
    try:
        for page_blocks in page_block_iter:
            page_lines = []
            for block in page_blocks:
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    spans = line.get("spans", [])
                    raw = "".join(str(span.get("text", "")) for span in spans)
                    text = raw.strip()
                    if text:
                        page_lines.append((line.get("bbox"), spans, raw, text))
            # 上下标在 PDF 里会拆成同排重叠的多个「行」；其中任一行只是公式碎片，
            # 单独转 OMML 会丢分子/分母并挤坏相邻文本框，整组都跳过行内转换。
            # 例外：很长的正文行只被极窄的上下标（≤24pt）轻擦时，不必整行跳过，
            # 只把被覆盖的那几个 span 记为 blocked，其余行内公式仍可转换。
            fragmented: set[int] = set()
            blocked_raw: dict[int, set[int]] = {}
            boxes = [
                tuple(float(value) for value in (item[0] or (0.0, 0.0, 0.0, 0.0)))
                for item in page_lines
            ]

            for first in range(len(page_lines)):
                x0a, y0a, x1a, y1a = boxes[first]
                height_a = y1a - y0a
                width_a = x1a - x0a
                for second in range(first + 1, len(page_lines)):
                    x0b, y0b, x1b, y1b = boxes[second]
                    height_b = y1b - y0b
                    width_b = x1b - x0b
                    if height_a <= 0 or height_b <= 0:
                        continue
                    overlap_x = min(x1a, x1b) - max(x0a, x0b)
                    overlap_y = min(y1a, y1b) - max(y0a, y0b)
                    if overlap_x <= 1.0 or overlap_y <= 0.5 * min(height_a, height_b):
                        continue
                    narrow_width = min(width_a, width_b)
                    # 正常排版里相邻/同排文本行也常在行尾横向轻擦 3-4 pt，
                    # 只有较窄的一行有 ≥15% 宽度落在对方里面才是被拆开的
                    # 上下标/上下限碎片；避免把整条正文行误跳过行内公式。
                    if narrow_width > 120.0 or overlap_x < 0.15 * narrow_width:
                        continue
                    if width_a >= width_b:
                        wide_index, narrow_index = first, second
                        wide_box, narrow_box = boxes[first], boxes[second]
                        wide_width, narrow_w = width_a, narrow_width
                    else:
                        wide_index, narrow_index = second, first
                        wide_box, narrow_box = boxes[second], boxes[first]
                        wide_width, narrow_w = width_b, narrow_width
                    # 长正文行只被同排上下标/根号等极小范围擦到时，不必整行退出：
                    # 只把重叠到的 span 记为 blocked，其余行内公式仍可安全转换。
                    # 若对方本身是极窄碎片行（≤24pt），仍整行跳过避免拆坏公式。
                    if wide_width > 140.0 and overlap_x <= min(24.0, 0.15 * wide_width):
                        wide_ok = _block_overlapping_line_spans(
                            page_lines, blocked_raw, wide_index, narrow_box
                        )
                        other_ok = narrow_w <= 24.0 or _block_overlapping_line_spans(
                            page_lines, blocked_raw, narrow_index, wide_box
                        )
                        if wide_ok and other_ok:
                            if narrow_w <= 24.0:
                                fragmented.add(narrow_index)
                            continue
                    fragmented.add(first)
                    fragmented.add(second)
            for index, (_, spans, raw, text) in enumerate(page_lines):
                if _fixed_formula_candidate(text, math_font_ratio(spans), source=True):
                    keys.add(_compact_formula_key(text))
                if index in fragmented or len(text) > 240:
                    continue
                lead = len(raw) - len(raw.lstrip())
                mask: list[bool] = []
                blocked: list[bool] = []
                covered = blocked_raw.get(index, set())
                cursor = 0
                for span in spans:
                    span_text = str(span.get("text", ""))
                    font = str(span.get("font", "")).lower()
                    is_math = any(hint in font for hint in MATH_FONT_HINTS)
                    mask.extend([is_math] * len(span_text))
                    blocked.extend(cursor + offset in covered for offset in range(len(span_text)))
                    cursor += len(span_text)
                mask = mask[lead : lead + len(text)]
                blocked = blocked[lead : lead + len(text)]
                if len(mask) != len(text) or not any(mask):
                    continue
                existing = inline_masks.get(text)
                if existing is not None:
                    mask = [a or b for a, b in zip(existing, mask, strict=True)]
                inline_masks[text] = tuple(mask)
                if any(blocked):
                    existing_blocked = inline_blocked.get(text)
                    if existing_blocked is not None:
                        blocked = [a or b for a, b in zip(existing_blocked, blocked, strict=True)]
                    inline_blocked[text] = tuple(blocked)
    finally:
        if document is not None:
            document.close()
    return keys, inline_masks, inline_blocked


def _pdf_formula_line_keys(source_pdf: Path) -> set[str]:
    """源 PDF 里数学字体/符号命中的公式行签名集合（兼容旧调用）。"""
    keys, _, _ = _pdf_formula_line_evidence(source_pdf)
    return keys


def _run_script_kind(run) -> str:
    """固定版式 run 的基线/字号是否为上下标（w:position，单位 half-points）。"""
    rpr = run.find(f"{_W}rPr")
    if rpr is None:
        return ""
    position = rpr.find(f"{_W}position")
    if position is not None:
        raw = position.get(f"{_W}val")
        try:
            value = int(raw) if raw is not None else 0
        except (TypeError, ValueError):
            value = 0
        if value >= 2:
            return "sup"
        if value <= -2:
            return "sub"
    valign = rpr.find(f"{_W}vertAlign")
    if valign is not None:
        value = valign.get(f"{_W}val")
        if value == "superscript":
            return "sup"
        if value == "subscript":
            return "sub"
    return ""


_SCRIPT_BASE_RE = re.compile(r"[0-9A-Za-z\u0370-\u03ff)\]}|]")


def _scripted_tokens_text(tokens: list[tuple[str, str]]) -> str:
    pieces: list[str] = []
    last_char = ""
    for kind, raw in tokens:
        if not kind:
            pieces.append(raw)
            if raw:
                last_char = raw[-1]
            continue
        inner = raw.strip()
        if not inner:
            pieces.append(raw)
            continue
        if last_char and _SCRIPT_BASE_RE.match(last_char):
            marker = "^" if kind == "sup" else "_"
            pieces.append(f"{marker}{{{inner}}}")
        else:
            pieces.append(inner)
            last_char = inner[-1]
    return "".join(pieces).strip()


def _fixed_paragraph_with_scripts(element) -> str:
    """把固定版式 run 的 w:position 基线信息重建为 LaTeX 上下标结构。

    仅当脚本紧跟在字母、数字、希腊字母或右括号/竖线之后才挂成 ``^{}``/``_{}``；
    像公式行尾被抬高的分子数字（前面是空格或运算符）保持普通文本，避免把
    ``= 1`` 误写成 ``=^{1}``。
    """
    tokens: list[tuple[str, str]] = []
    for run in element.iter(f"{_W}r"):
        text = "".join(node.text or "" for node in run.iter(f"{_W}t"))
        if not text:
            continue
        kind = _run_script_kind(run)
        if tokens and tokens[-1][0] == kind:
            tokens[-1] = (kind, tokens[-1][1] + text)
        else:
            tokens.append((kind, text))
    return _scripted_tokens_text(tokens)


def _fixed_span_with_scripts(element, start: int, end: int) -> str:
    """按字符区间提取固定版式 run 文本，并保留该区间内的 w:position 上下标。"""
    chars: list[tuple[str, str]] = []
    for run in element.findall(f"{_W}r"):
        text = "".join(node.text or "" for node in run.iter(f"{_W}t"))
        if not text:
            continue
        kind = _run_script_kind(run)
        chars.extend((char, kind) for char in text)
    if not chars or start < 0 or end > len(chars) or start >= end:
        return ""
    tokens: list[tuple[str, str]] = []
    for char, kind in chars[start:end]:
        if tokens and tokens[-1][0] == kind:
            tokens[-1] = (kind, tokens[-1][1] + char)
        else:
            tokens.append((kind, char))
    return _scripted_tokens_text(tokens)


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


def _fixed_inline_fragment_ok(fragment: str, source_math_ratio: float) -> bool:
    """固定版式正文行内公式片段的保守边界：源数学字体占比、括号平衡、无叙述词。"""
    if source_math_ratio < 0.35:
        return False
    text = fragment.strip()
    if not (2 <= len(text) <= 80):
        return False
    if any("\u4e00" <= char <= "\u9fff" for char in text):
        return False
    if text[0] in ")]}" or text[-1] in "([{":
        return False
    pairs = {")": "(", "]": "[", "}": "{"}
    stack: list[str] = []
    for char in text:
        if char in "([{":
            stack.append(char)
        elif char in pairs:
            if not stack or stack[-1] != pairs[char]:
                return False
            stack.pop()
    if stack:
        return False
    words = [word.lower() for word in _INLINE_PROSE_WORD_RE.findall(text)]
    if any(word in _INLINE_PROSE_REJECT_WORDS for word in words):
        return False
    if not re.search(r"[A-Za-z\u0370-\u03ff]", text):
        return False
    return bool(
        re.search(
            r"[0-9\u0370-\u03ff=<>≤≥≈≠±×÷→←↔∈⊂⊃∑∫√∞^_/|+\-−∗·∂∥⊤≃⪯≅∼≍≺≻′]",
            text,
        )
    )


def _fragment_has_unmasked_prose_word(fragment: str, mask: tuple[bool, ...], start: int) -> bool:
    """粘连在 ∞/括号后的英文连接词（源字体非数学字体）不能混进公式片段。"""
    for match in re.finditer(r"[A-Za-z]{2,}", fragment):
        if match.group().lower() not in _INLINE_PROSE_REJECT_WORDS:
            continue
        indices = range(start + match.start(), start + match.end())
        if sum(1 for index in indices if index < len(mask) and mask[index]) < len(indices) / 2:
            return True
    return False


def _plain_fixed_text_runs_only(element) -> bool:
    """行内重写会按字符偏移重建 run，仅接受只含 rPr/w:t 的纯文本 run。"""
    for child in element:
        if child.tag == f"{_W}pPr":
            continue
        if child.tag != f"{_W}r":
            return False
        for node in child:
            if node.tag not in {f"{_W}rPr", f"{_W}t"}:
                return False
    return True


def _rewrite_fixed_paragraph_with_inline_formulas(
    element,
    replacements: list[tuple[int, int, str]],
) -> int:
    """保留固定版式原 run 格式/基线，只把正文中的公式片段替换为行内 OMML。"""
    import copy

    from docx.oxml import OxmlElement

    from .omml import latex_to_omml

    runs = []
    offset = 0
    for run in element.findall(f"{_W}r"):
        text = "".join(node.text or "" for node in run.iter(f"{_W}t"))
        if not text:
            continue
        rpr = run.find(f"{_W}rPr")
        end = offset + len(text)
        runs.append((offset, end, text, copy.deepcopy(rpr) if rpr is not None else None))
        offset = end

    pieces: list[tuple[str, object]] = []
    cursor = 0
    for start, end, latex in replacements:
        if start > cursor:
            pieces.append(("text", (cursor, start)))
        pieces.append(("omml", latex))
        cursor = end
    if cursor < offset:
        pieces.append(("text", (cursor, offset)))

    for child in list(element):
        if child.tag != f"{_W}pPr":
            element.remove(child)
    for kind, value in pieces:
        if kind == "omml":
            element.append(latex_to_omml(str(value))[0])
            continue
        if not isinstance(value, tuple):
            continue
        seg_start = int(value[0])
        seg_end = int(value[1])
        for rstart, rend, text, rpr in runs:
            lo = max(seg_start, rstart)
            hi = min(seg_end, rend)
            if lo >= hi:
                continue
            chunk = text[lo - rstart : hi - rstart]
            if not chunk:
                continue
            run = OxmlElement("w:r")
            if rpr is not None:
                run.append(copy.deepcopy(rpr))
            node = OxmlElement("w:t")
            node.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            node.text = xml_safe(chunk)
            run.append(node)
            element.append(run)
    return len(replacements)


def restore_formulas_fixed_layout(
    docx_path: Path | DocumentObject,
    source_pdf: Path | None = None,
    *,
    pdf_text_cache: dict[int, list[dict]] | None = None,
) -> int:
    """在固定版式 docx 的文本框内，把安全公式行原地转为可编辑 OMML。

    固定版式为了字宽一致常把数学字体映射成 Times New Roman，DOCX run 上读不到
    数学字体；因此优先用 DOCX 自身数学字体，其次用源 PDF 文本层里数学字体占比
    高的公式行签名逐字匹配。转换前还会读取 run 的 ``w:position`` 基线偏移，把
    上下标重建为 LaTeX ``^{}/_{}`` 结构。只处理 ``w:txbxContent`` 内的段落，
    保留段落 ``w:pPr``，不改变文本框定位与行距。带 ``source_pdf`` 时还可识别
    正文行内数学片段（源 PDF 数学字体占比 ≥0.35），保留周围正文 run，仅把片段
    换成行内 ``m:oMath``；无源 PDF 时仍只做整行公式。返回转换的文本框段落数。
    """
    from convert_tool.infrastructure.analysis.formula import to_latex

    from .omml import latex_to_omml

    try:
        import docx  # noqa: F401 - 确认依赖存在
    except ImportError:  # pragma: no cover - 可选依赖
        return 0

    from docx.text.paragraph import Paragraph

    document, owned = load_docx(docx_path)
    if source_pdf is not None:
        source_keys, inline_masks, inline_blocked = _pdf_formula_line_evidence(
            source_pdf, cached_blocks=pdf_text_cache
        )
    else:
        source_keys, inline_masks, inline_blocked = set(), {}, {}
    converted = 0
    for text_box in document.element.body.iter(f"{_W}txbxContent"):
        for element in text_box.iter(f"{_W}p"):
            paragraph = Paragraph(element, document)
            raw_text = paragraph.text
            text = raw_text.strip()
            own_match = _fixed_formula_candidate(text, _paragraph_math_font_ratio(element))
            source_match = bool(
                source_keys
                and _fixed_formula_shape_ok(text, strict=True)
                and len(_formula_signature(text)) >= 4
                and _compact_formula_key(text) in source_keys
            )
            if not own_match and not source_match:
                if (
                    not inline_masks
                    or raw_text != text
                    or not text
                    or len(text) > 240
                    or not _is_plain_run_paragraph(element)
                    or not _plain_fixed_text_runs_only(element)
                ):
                    continue
                mask = inline_masks.get(text)
                if mask is None or len(mask) != len(text):
                    continue
                blocked = inline_blocked.get(text)
                replacements: list[tuple[int, int, str]] = []
                for start, end in _inline_math_spans(text, allow_mixed_identifiers=True):
                    if blocked is not None and any(blocked[start:end]):
                        continue
                    chars = [index for index in range(start, end) if not text[index].isspace()]
                    if not chars:
                        continue
                    source_math_ratio = sum(1 for index in chars if mask[index]) / len(chars)
                    fragment = text[start:end]
                    if not _fixed_inline_fragment_ok(fragment, source_math_ratio):
                        continue
                    if _fragment_has_unmasked_prose_word(fragment, mask, start):
                        continue
                    latex_source = _fixed_span_with_scripts(element, start, end) or fragment
                    try:
                        latex = to_latex(latex_source)
                        omath = latex_to_omml(latex)[0]
                    except (ValueError, TypeError, IndexError):
                        continue
                    if not latex or not _visible_omml_text(omath).strip():
                        continue
                    replacements.append((start, end, latex))
                if not replacements:
                    continue
                if _rewrite_fixed_paragraph_with_inline_formulas(element, replacements):
                    converted += 1
                continue
            latex_source = _fixed_paragraph_with_scripts(element) or text
            try:
                omath = latex_to_omml(to_latex(latex_source))
            except (ValueError, TypeError):
                continue
            for child in list(element):
                if child.tag != f"{_W}pPr":
                    element.remove(child)
            element.append(omath)
            converted += 1
    if converted:
        commit_docx(document, docx_path, owned=owned)
    return converted


# pix2tex 是 350MB 级深度学习模型：只对「PDF 文本层公式行 ↔ DOCX 段落」签名
# 完全一致、且启发式未命中的段落兜底，每次转换最多 OCR 这么多个公式。
_FORMULA_OCR_LIMIT = 300
_FORMULA_OCR_MIN_SIGNATURE = 4
_FORMULA_OCR_COVERAGE = 0.6
_FORMULA_OCR_ZOOM = 3.0
_FORMULA_OCR_PADDING = 3.0
_M_OMATH = "{http://schemas.openxmlformats.org/officeDocument/2006/math}oMath"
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


_FORMULA_OCR_COMMAND = re.compile(r"\\([A-Za-z]+)")
_SOURCE_ARROWS = ("←", "→", "↔", "⇒", "⇐", "⟶", "⟵", "↦")
_FORMULA_OCR_MAX_GROWTH = 3
_FORMULA_OCR_MAX_EXTRA_CHARS = 12


def _normalize_recognized_latex(latex: str, source_text: str) -> str:
    """修正 pix2tex 在窄裁剪里把负号识别成 `\\leftarrow` 的高频错读。

    仅当源文本含负号且不含箭头时替换；源文本本身有箭头就保持识别结果。
    """
    if "\\leftarrow" not in latex:
        return latex
    has_source_arrow = any(token in source_text for token in _SOURCE_ARROWS)
    has_source_minus = "−" in source_text or "-" in source_text
    if has_source_minus and not has_source_arrow:
        return latex.replace("\\leftarrow", "-")
    return latex


def _visible_omml_text(omath) -> str:
    return "".join(node.text or "" for node in omath.iter(_M_TEXT))


def _ocr_latex_acceptable(latex: str, source_signature: str) -> bool:
    """OCR 结果的保守校验：命令白名单 + 可见文本覆盖率 + 长度膨胀上限。"""
    from .omml import SUPPORTED_LATEX_COMMANDS, latex_to_omml

    commands = set(_FORMULA_OCR_COMMAND.findall(latex))
    if not commands <= SUPPORTED_LATEX_COMMANDS:
        return False
    if len(latex) > max(len(source_signature) * 8, len(source_signature) + 48):
        return False
    try:
        omath = latex_to_omml(latex)
    except (ValueError, TypeError):
        return False
    visible_signature = _formula_signature(_visible_omml_text(omath))
    if not visible_signature:
        return False
    # 识别结果明显比源文本长（重复符号 / 乱码循环）时拒绝。
    growth_limit = max(
        len(source_signature) * _FORMULA_OCR_MAX_GROWTH,
        len(source_signature) + _FORMULA_OCR_MAX_EXTRA_CHARS,
    )
    if len(visible_signature) > growth_limit:
        return False
    return _bigram_coverage(source_signature, _bigrams(visible_signature)) >= _FORMULA_OCR_COVERAGE


def _pdf_formula_lines(source_pdf: Path) -> list[dict]:
    """按文档顺序取源 PDF 文本层的公式行（页号 / 行框 / 原文 / 去空白文本 / 签名）。"""
    from convert_tool.infrastructure.analysis.formula import is_formula_line, math_font_ratio
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    entries: list[dict] = []
    document = load_pymupdf().open(str(source_pdf))
    try:
        for page_index, page in enumerate(document):
            for block in page.get_text("dict")["blocks"]:
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    spans = line.get("spans", [])
                    text = "".join(str(span.get("text", "")) for span in spans).strip()
                    if not is_formula_line(text, math_font_ratio(spans)):
                        continue
                    if _looks_like_prose(text):
                        continue  # 正文行里夹一个 ∂ 之类会被 looks_like_formula 命中，不送 OCR
                    signature = _formula_signature(text)
                    if len(signature) < _FORMULA_OCR_MIN_SIGNATURE:
                        continue
                    entries.append(
                        {
                            "page": page_index,
                            "bbox": tuple(line["bbox"]),
                            "text": text,
                            "compact": "".join(text.split()),
                            "signature": signature,
                        }
                    )
    finally:
        document.close()
    return entries


def _render_formula_crop(pdf_document, page_index: int, bbox) -> bytes:
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    pymupdf = load_pymupdf()
    page = pdf_document[page_index]
    rect = pymupdf.Rect(*bbox)
    rect = pymupdf.Rect(
        rect.x0 - _FORMULA_OCR_PADDING,
        rect.y0 - _FORMULA_OCR_PADDING,
        rect.x1 + _FORMULA_OCR_PADDING,
        rect.y1 + _FORMULA_OCR_PADDING,
    )
    rect &= page.rect
    if rect.is_empty or rect.width < 2 or rect.height < 2:
        return b""
    zoom = pymupdf.Matrix(_FORMULA_OCR_ZOOM, _FORMULA_OCR_ZOOM)
    return page.get_pixmap(matrix=zoom, clip=rect).tobytes("png")


def _ocr_entry_latex(pdf_document, recognizer, entry: dict) -> str | None:
    """渲染公式行框 → OCR → 归一/清理/校验；不可用或校验不过返回 None。"""
    from .omml import sanitize_latex

    png = _render_formula_crop(pdf_document, entry["page"], entry["bbox"])
    if not png:
        return None
    try:
        raw_latex = recognizer.recognize(image=png)
    except Exception:
        return None
    if not raw_latex:
        return None
    latex = sanitize_latex(_normalize_recognized_latex(raw_latex, entry["text"]))
    if not latex or not _ocr_latex_acceptable(latex, entry["signature"]):
        return None
    return latex


_INLINE_MIN_COMPACT = 6


def _compact_offsets(text: str) -> tuple[str, list[int]]:
    """去掉所有空白；`offsets[i]` 是 compact 第 i 个字符在原文里的下标。"""
    chars: list[str] = []
    offsets: list[int] = []
    for index, char in enumerate(text):
        if char.isspace():
            continue
        chars.append(char)
        offsets.append(index)
    return "".join(chars), offsets


def _inline_formula_spans(text: str, ordered_entries: list[dict]) -> list[tuple[int, int, dict]]:
    """找出段落文本里与 PDF 公式行去空白文本完全一致、互不重叠的区间。

    pdf2docx 会把同一行的「正文 + 公式」并成一段，还会吞掉中间空格；按「去空白后
    完全一致」的长行优先匹配，能安全定位公式片段而不动周围正文。
    """
    compact, offsets = _compact_offsets(text)
    if len(compact) < _INLINE_MIN_COMPACT:
        return []
    occupied = [False] * len(compact)
    spans: list[tuple[int, int, dict]] = []
    for entry in ordered_entries:
        needle = entry["compact"]
        if len(needle) < _INLINE_MIN_COMPACT:
            continue
        start = compact.find(needle)
        while start != -1:
            end = start + len(needle)
            if not any(occupied[start:end]):
                for index in range(start, end):
                    occupied[index] = True
                spans.append((offsets[start], offsets[end - 1] + 1, entry))
                break
            start = compact.find(needle, start + 1)
    spans.sort(key=lambda span: span[0])
    return spans


def _rewrite_paragraph_with_formulas(paragraph, replacements: list[tuple[int, int, str]]) -> None:
    """按 [(原文起, 原文止, latex)] 重建段落：正文留普通 run，公式片段插入行内 OMML。"""
    import copy

    from docx.oxml import OxmlElement

    from .omml import latex_to_omml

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


def restore_formulas_ocr(
    docx_path: Path | DocumentObject,
    source_pdf: Path,
    recognizer=None,
) -> int:
    """用 pix2tex 识别 PDF 公式行的裁剪图，把文本层失真的公式替换为 OMML。

    两阶段，都以「和源 PDF 公式行严格对得上」为前提：
    1. 整段公式：段落签名（ASCII 字母数字小写）与公式行**完全一致**时整段替换；
    2. 段内公式：pdf2docx 把「正文 + 公式」并成一段时，按去空白文本完全一致的
       公式行定位片段，只替换公式片段、保留周围正文为普通 run（正文不再被整段
       变成斜体公式字）。

    识别结果做命令白名单 / 可见文本覆盖率 / 长度膨胀校验，不过就保留原文；
    pix2tex 不可用直接返回 0；单文档最多 OCR `_FORMULA_OCR_LIMIT` 次。
    """
    from collections import deque

    try:
        import docx  # noqa: F401 - 确认依赖存在
    except ImportError:  # pragma: no cover - 可选依赖
        return 0

    from convert_tool.infrastructure.analysis.recognizers import InProcessPix2TexRecognizer
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    from .omml import latex_to_omml

    if recognizer is None:
        recognizer = InProcessPix2TexRecognizer()
    try:
        if not recognizer.available:
            return 0
    except Exception:  # 可选后端探测失败按不可用处理
        return 0

    document, owned = load_docx(docx_path)
    paragraphs = [
        paragraph
        for paragraph in _all_document_paragraphs(document)
        if paragraph._p.find(_M_OMATH) is None and paragraph.text.strip()
    ]
    if not paragraphs:
        return 0

    entries = _pdf_formula_lines(Path(source_pdf))
    if not entries:
        return 0

    pending: dict[str, list] = {}
    for paragraph in paragraphs:
        signature = _formula_signature(paragraph.text.strip())
        if len(signature) < _FORMULA_OCR_MIN_SIGNATURE:
            continue
        pending.setdefault(signature, []).append(paragraph)
    queues: dict[str, deque[dict]] = {}
    for entry in entries:
        if entry["signature"] in pending:
            queues.setdefault(entry["signature"], deque()).append(entry)

    converted = 0
    calls = 0
    cache: dict[int, str | None] = {}
    replaced_ids: set[int] = set()
    pdf_document = load_pymupdf().open(str(source_pdf))

    def recognize_entry(entry: dict) -> str | None:
        """同一 PDF 行框只 OCR 一次（重复公式行复用结果）。"""
        nonlocal calls
        key = id(entry)
        if key in cache:
            return cache[key]
        calls += 1
        latex = _ocr_entry_latex(pdf_document, recognizer, entry)
        cache[key] = latex
        return latex

    try:
        # 阶段一：签名完全一致的独立公式段，整段替换。
        for signature, targets in pending.items():
            queue = queues.get(signature)
            while queue and targets and calls < _FORMULA_OCR_LIMIT:
                paragraph = targets.pop(0)
                entry = queue.popleft()
                latex = recognize_entry(entry)
                if latex is None:
                    continue
                element = paragraph._p
                for child in list(element):
                    if child.tag != f"{_W}pPr":
                        element.remove(child)
                element.append(latex_to_omml(latex))
                replaced_ids.add(id(element))
                converted += 1

        # 阶段二：段落内嵌的公式片段，只替换完全对得上的片段。
        if calls < _FORMULA_OCR_LIMIT:
            ordered = sorted(entries, key=lambda entry: len(entry["compact"]), reverse=True)
            for paragraph in paragraphs:
                if calls >= _FORMULA_OCR_LIMIT:
                    break
                if id(paragraph._p) in replaced_ids:
                    continue
                spans = _inline_formula_spans(paragraph.text, ordered)
                if not spans:
                    continue
                replacements: list[tuple[int, int, str]] = []
                for start, end, entry in spans:
                    if id(entry) not in cache and calls >= _FORMULA_OCR_LIMIT:
                        break
                    latex = recognize_entry(entry)
                    if latex is None:
                        continue
                    replacements.append((start, end, latex))
                if replacements:
                    _rewrite_paragraph_with_formulas(paragraph, replacements)
                    converted += len(replacements)
    finally:
        pdf_document.close()

    if converted:
        commit_docx(document, docx_path, owned=owned)
    return converted


def restore_merged_columns(docx_path: Path | DocumentObject) -> int:
    """把「合并单元格被展开」的重复列还原为 Word 的合并单元格，返回合并数。

    pdf2docx 不写 `gridSpan`：原 PDF 里横向合并的单元格（如电子发票的
    「名称：南京中兴新软件…」「价税合计（大写）」「项目名称 规格型号 …」行）
    会被展开成多个并列单元格，并**把同一份内容复制到每一列**——用户在 Word
    里看到的就是整行内容重复。

    判定：同一行内**相邻且内容完全相同**的非空单元格即是被展开的合并单元格。
    还原方式与 Word 原生一致——保留首列、删除其余列的 tc、给首列加
    `gridSpan`，而不是简单删列（删列会丢掉真实存在的多列结构）。
    """
    try:
        import docx  # noqa: F401 - 确认依赖存在
    except ImportError:  # pragma: no cover - 可选依赖
        return 0

    document, owned = load_docx(docx_path)
    merged = 0
    for table in document.tables:
        merged += _merge_expanded_cells(table)
    if merged:
        commit_docx(document, docx_path, owned=owned)
    return merged


def _merge_expanded_cells(table) -> int:
    """把每行内相邻且内容相同的单元格还原为合并单元格；返回合并数。

    必须操作底层的**物理** `w:tc` 列表：python-docx 的 `row.cells` 是逻辑视图，
    会按 `gridSpan` 把同一个 tc 展开成多个引用，据此删除会误删相邻单元格。
    """
    merged = 0
    for row in table.rows:
        cells = row._tr.findall(f"{_W}tc")
        if len(cells) < 2:
            continue
        index = 0
        while index < len(cells) - 1:
            text = _cell_text(cells[index])
            if not text:
                index += 1
                continue
            end = index + 1
            while end < len(cells) and _cell_text(cells[end]) == text:
                end += 1
            span = end - index
            if span > 1:
                _apply_horizontal_merge(cells, index, span)
                merged += 1
                # 合并后逻辑列数减少，继续从合并点右侧判断
                index = end
                continue
            index = end
    return merged


def _cell_text(cell) -> str:
    """取 tc 的全部文本（w:t 拼接）。"""
    parts = [node.text or "" for node in cell.iter(f"{_W}t")]
    return "".join(parts).strip()


def _apply_horizontal_merge(cells: list, start: int, span: int) -> bool:
    """把 cells[start] 与其后 span-1 个 tc 合并为一格（Word 的 gridSpan）。"""
    keep = cells[start]
    for cell in cells[start + 1 : start + span]:
        parent = cell.getparent()
        if parent is not None:
            parent.remove(cell)
    properties = keep.find(f"{_W}tcPr")
    if properties is None:
        properties = keep.makeelement(f"{_W}tcPr", {})
        keep.insert(0, properties)
    existing = properties.find(f"{_W}gridSpan")
    if existing is not None:
        properties.remove(existing)
    span_element = properties.makeelement(f"{_W}gridSpan", {f"{_W}val": str(span)})
    properties.append(span_element)
    return True


def restore_image_position(docx_path: Path | DocumentObject, source_pdf: Path) -> int:
    """把浮动图/图注移到正确位置，返回移动次数。

    1. 每页至多一个图片块且有图注时，先按源 PDF 坐标把「图片 + 图注」配成整体，
       放到与图片纵向重叠的环绕文字之后、图注下方正文之前；支持多页各一张图。
    2. 无图注的单图沿用旧逻辑：移到与其垂直重叠的文字之后。
    3. 多图且不是「每页单图」的表单/发票：pdf2docx 会把图片堆到段首，表格被推到图片
       之后。按 PDF 图片的 y 坐标把图片段落集中到第一个含文字的段落之后、第一个表格
       之前——还原「图片在页面上方、表格在下方」（电子发票即此结构）。
    """
    try:
        import docx  # noqa: F401 - 确认依赖存在
    except ImportError:  # pragma: no cover - 可选依赖
        return 0

    document, owned = load_docx(docx_path)
    body = document.element.body
    # 用 xpath 统计含 drawing 的段落（比 inline_shapes 更全面，涵盖浮动图）。
    image_paragraphs = [
        elem for elem in body if elem.tag == f"{_W}p" and elem.xpath(".//w:drawing")
    ]
    shape_count = len(image_paragraphs)
    if shape_count == 0:
        return 0
    moved = _restore_figures_with_caption(document, source_pdf)
    if moved is None:
        if shape_count == 1:
            moved = _restore_single_image_legacy(document, source_pdf)
        else:
            moved = _restore_multi_image(document, source_pdf)
    if moved:
        commit_docx(document, docx_path, owned=owned)
    return moved


def _restore_single_image_legacy(document, source_pdf: Path) -> int:
    """无图注单图：移到与其垂直重叠的文字之后。"""
    overlap = _pdf_image_overlap(source_pdf)
    if overlap is None:
        return 0
    _, overlapping = overlap
    if not overlapping:
        return 0

    paragraphs = list(document.paragraphs)
    image_paragraph = next(
        (paragraph for paragraph in paragraphs if paragraph._p.xpath(".//w:drawing")), None
    )
    if image_paragraph is None:
        return 0
    target = next(
        (paragraph for paragraph in paragraphs if paragraph.text.strip() in overlapping),
        None,
    )
    if target is None:
        return 0
    parent = image_paragraph._p.getparent()
    target_parent = target._p.getparent()
    if parent is None or target_parent is None or parent is not target_parent:
        return 0
    parent.remove(image_paragraph._p)
    target._p.addnext(image_paragraph._p)
    return 1


_CAPTION_RE = re.compile(
    r"^\s*(?:图\s*[0-9０-９一二三四五六七八九十]+|(?:fig(?:ure)?\.?)\s*\d+)(?![0-9])",
    re.IGNORECASE,
)


def _norm_text(text: str) -> str:
    return re.sub(r"\s+", "", text or "").lower()


def _figures_form_one_group(figures: list[dict]) -> bool:
    """同页多张图片需彼此邻近（横纵间隙均 ≤80pt）才视为一张组合图。"""
    boxes = [tuple(float(v) for v in figure["bbox"]) for figure in figures]
    for index, first in enumerate(boxes):
        for second in boxes[index + 1 :]:
            dx = max(0.0, max(first[0], second[0]) - min(first[2], second[2]))
            dy = max(0.0, max(first[1], second[1]) - min(first[3], second[3]))
            if dx > 80 or dy > 80:
                return False
    return True


def _pdf_figure_contexts(source: Path) -> list[dict] | None:
    """提取每页单图片块的 bbox、纵向重叠文字（底行优先）和最近图注。

    任一含图页有多个图片块（组合图/发票碎片）时返回 None，避免误搬图片；
    完全无图片或路径不可读也返回 None，走旧逻辑。
    """
    try:
        import pymupdf
    except ImportError:  # pragma: no cover - 可选依赖
        return None
    try:
        document = pymupdf.open(str(source))
    except Exception:  # noqa: BLE001 - 源 PDF 不可读时退回旧逻辑
        return None
    try:
        pages: list[tuple[int, list, list]] = []
        for page_index in range(len(document)):
            page = document[page_index]
            blocks = page.get_text("dict")["blocks"]
            images = [block for block in blocks if block.get("type") == 1]
            if images:
                # 过滤掉页眉页脚里的极小装饰图/图标；只要发现被过滤的块就整体放弃，
                # 避免源图数量与 DOCX 中 drawing 数量不一致时错误配对。
                figures = [
                    block
                    for block in images
                    if float(block["bbox"][2] - block["bbox"][0]) >= 24
                    and float(block["bbox"][3] - block["bbox"][1]) >= 24
                ]
                if len(figures) != len(images) or not figures:
                    return None
                if len(figures) > 1 and not _figures_form_one_group(figures):
                    return None
                pages.append((page_index, blocks, figures))
        if not pages:
            return None
        contexts = []
        for page_index, blocks, figures in pages:
            rect = (
                min(float(image["bbox"][0]) for image in figures),
                min(float(image["bbox"][1]) for image in figures),
                max(float(image["bbox"][2]) for image in figures),
                max(float(image["bbox"][3]) for image in figures),
            )
            lines = []
            for block in blocks:
                for line in block.get("lines", []):
                    text = "".join(span.get("text", "") for span in line.get("spans", [])).strip()
                    if text:
                        lines.append((tuple(float(v) for v in line["bbox"]), text))
            if len(figures) > 1:
                captions = set()
                for figure in figures:
                    fb = tuple(float(v) for v in figure["bbox"])
                    for bbox, text in lines:
                        if not _CAPTION_RE.match(text):
                            continue
                        if bbox[2] < fb[0] or bbox[0] > fb[2]:
                            continue
                        if fb[3] - 2 <= bbox[1] <= fb[3] + 90:
                            captions.add((bbox, text))
                        elif fb[1] - 60 <= bbox[3] <= fb[1] + 2:
                            captions.add((bbox, text))
                if len(captions) > 1:
                    return None
            caption_line = None
            caption_above = False
            below = [
                (bbox, text)
                for bbox, text in lines
                if _CAPTION_RE.match(text) and bbox[1] >= rect[3] - 2 and bbox[1] - rect[3] <= 90
            ]
            if below:
                if len(figures) > 1 and len({text for _bbox, text in below}) > 1:
                    return None
                caption_line = min(below, key=lambda item: item[0][1])[1]
            else:
                above = [
                    (bbox, text)
                    for bbox, text in lines
                    if _CAPTION_RE.match(text)
                    and bbox[3] <= rect[1] + 2
                    and rect[1] - bbox[3] <= 60
                ]
                if above:
                    if len(figures) > 1 and len({text for _bbox, text in above}) > 1:
                        return None
                    caption_line = max(above, key=lambda item: item[0][3])[1]
                    caption_above = True
            overlapping_raw = [
                (bbox, text)
                for bbox, text in lines
                if not (bbox[3] < rect[1] or bbox[1] > rect[3]) and text != caption_line
            ]
            # 底行优先，确保“放到环绕文字之后”锚定在垂直方向最靠下的那行文字。
            overlapping_raw.sort(key=lambda item: item[0][3], reverse=True)
            overlapping = []
            seen = set()
            for _bbox, text in overlapping_raw:
                if text not in seen:
                    seen.add(text)
                    overlapping.append(text)
            contexts.append(
                {
                    "page": page_index,
                    "rect": rect,
                    "image_count": len(figures),
                    "overlapping": overlapping,
                    "caption": caption_line,
                    "caption_above": caption_above,
                }
            )
        return contexts
    finally:
        document.close()


def _paragraph_positions(body) -> tuple[list, dict]:
    elements = [elem for elem in body if elem.tag in {f"{_W}p", f"{_W}tbl"}]
    return elements, {id(elem): index for index, elem in enumerate(elements)}


def _restore_figures_with_caption(document, source_pdf: Path) -> int | None:
    """每页单张或同组多张图片共享图注时，批量配图注并归位；不适用返回 None。"""
    contexts = _pdf_figure_contexts(source_pdf)
    if not contexts or not any(context.get("caption") for context in contexts):
        return None
    body = document.element.body
    image_paragraphs = [
        elem for elem in body if elem.tag == f"{_W}p" and elem.xpath(".//w:drawing")
    ]
    groups = _group_image_paragraphs(contexts, image_paragraphs)
    if groups is None:
        return None
    moved = 0
    for context, image_ps in zip(contexts, groups, strict=True):
        if not context.get("caption"):
            continue
        result = _restore_figure_with_caption(document, context, image_ps)
        if result:
            moved += result
    return moved


def _group_image_paragraphs(contexts: list[dict], image_paragraphs: list) -> list[list] | None:
    """按源页图片块数量把 DOCX 图片段落分页配对；同一段里含多张图也算同组。"""
    groups: list[list] = []
    cursor = 0
    for context in contexts:
        need = int(context.get("image_count", 1))
        if need <= 0:
            return None
        taken = []
        count = 0
        while cursor < len(image_paragraphs) and count < need:
            paragraph = image_paragraphs[cursor]
            drawings = len(paragraph.xpath(".//w:drawing"))
            if drawings <= 0 or count + drawings > need:
                return None
            taken.append(paragraph)
            count += drawings
            cursor += 1
        if count != need:
            return None
        groups.append(taken)
    if cursor != len(image_paragraphs):
        return None
    return groups


def _restore_figure_with_caption(document, context: dict, image_ps: list) -> int | None:
    """把一组图片段落与其源 PDF 图注配成整体，放到环绕文字之后。"""
    body = document.element.body
    if not image_ps or any(image_p.getparent() is not body for image_p in image_ps):
        return None
    elements, positions = _paragraph_positions(body)
    if any(id(image_p) not in positions for image_p in image_ps):
        return None
    image_index = positions[id(image_ps[0])]
    image_set = set(image_ps)
    caption_norm = _norm_text(str(context.get("caption") or ""))
    if not caption_norm:
        return None
    caption_candidates = []
    for elem in elements:
        if elem in image_set or elem.tag != f"{_W}p" or elem.xpath(".//w:drawing"):
            continue
        text_norm = _norm_text(_paragraph_text(elem))
        if caption_norm in text_norm:
            caption_candidates.append((abs(positions[id(elem)] - image_index), elem))
    if not caption_candidates:
        return None
    caption_p = min(caption_candidates, key=lambda item: item[0])[1]

    overlap_norms = [
        _norm_text(line) for line in context.get("overlapping", []) if _norm_text(line)
    ]
    anchor = None
    for part in overlap_norms:
        if len(part) < 3:
            continue
        matches = []
        for elem in elements:
            if (
                elem in {*image_set, caption_p}
                or elem.tag != f"{_W}p"
                or elem.xpath(".//w:drawing")
            ):
                continue
            text_norm = _norm_text(_paragraph_text(elem))
            if text_norm and part in text_norm:
                matches.append(elem)
        if matches:
            anchor = min(matches, key=lambda elem: abs(positions[id(elem)] - image_index))
            break
    if anchor is None:
        return None
    desired_order = (
        [caption_p, *image_ps] if context.get("caption_above") else [*image_ps, caption_p]
    )
    if _figure_block_placed(elements, anchor, desired_order):
        return 0
    if anchor.getparent() is not body or caption_p.getparent() is not body:
        return None
    reference = anchor
    for elem in desired_order:
        if elem.getparent() is not None:
            elem.getparent().remove(elem)
        reference.addnext(elem)
        reference = elem
    return 1


def _figure_block_placed(elements: list, anchor, desired_order: list) -> bool:
    """图片与图注是否已经紧邻排在环绕文字锚点之后（忽略空段）。"""
    if anchor is None:
        return False
    anchor_index = elements.index(anchor)
    nonempty = [
        elem
        for elem in elements[anchor_index + 1 :]
        if elem.tag == f"{_W}tbl"
        or (elem.tag == f"{_W}p" and (_paragraph_text(elem) or elem.xpath(".//w:drawing")))
    ]
    return len(nonempty) >= len(desired_order) and all(
        placed is wanted for placed, wanted in zip(nonempty, desired_order, strict=False)
    )


def _paragraph_text(elem) -> str:
    return "".join(node.text or "" for node in elem.iter(f"{_W}t")).strip()


def _first_section_elements(body) -> list:
    """取文档第一个节（单页）的顶层元素，遇到节分隔即停止。"""
    elements = []
    for elem in body:
        if elem.tag == f"{_W}sectPr":
            break
        elements.append(elem)
        if elem.tag == f"{_W}p":
            p_pr = elem.find(f"{_W}pPr")
            if p_pr is not None and p_pr.find(f"{_W}sectPr") is not None:
                break
    return elements


def _restore_multi_image(document, source_pdf: Path) -> int:
    """多图：把表格之后被 pdf2docx 堆到文末的图片移回表格之前。

    仅处理**单节（单页）文档**，且只移动第一个表格之后的顶层图片段落。
    多页文档的每一节都有自己的页眉页脚图和插图；旧实现遍历整个 body，会把
    所有页的图片都搬到第一页标题后，造成页数暴涨和图片错位，这里直接跳过。
    """
    body = document.element.body
    if sum(1 for _ in body.iter(f"{_W}sectPr")) > 1:
        return 0
    elements = _first_section_elements(body)
    tables = [elem for elem in elements if elem.tag == f"{_W}tbl"]
    if not tables:
        return 0
    first_table = tables[0]
    table_index = elements.index(first_table)
    moved = 0
    for index, elem in enumerate(elements):
        if index <= table_index:
            continue
        if elem.tag != f"{_W}p" or not elem.xpath(".//w:drawing"):
            continue
        parent = elem.getparent()
        if parent is None:
            continue
        parent.remove(elem)
        first_table.addprevious(elem)
        moved += 1
    return moved


def restore_title_center(docx_path: Path | DocumentObject) -> int:
    """把大字号标题从混合段落中拆出并居中，返回拆分数。

    pdf2docx 会把同一 y 行附近的文字合并成一个段落用 tab 分隔——标题「电子发票
    （普通发票）」(20pt) 与发票号/开票日期(9.5pt) 被塞进同一个 ``align=left``
    段落，标题既不居中也不独立。

    判定必须**相对本段正文**而不是绝对字号：卫生标准这类公文的正文本身就是 17–20 pt，
    按「≥15pt 即标题」会把每一行都拆成独立居中段落，实测把 61 页文档撑成 4371 段、
    336 页，且正文全被居中。现在只有同时满足三条才拆：

    1. 该 run 字号 ≥ ``max(_TITLE_MIN_PT, _TITLE_RATIO × 本段正文字号)``；
    2. 该 run 文字不超过 ``_TITLE_MAX_CHARS``（标题短，正文长）；
    3. 段内确实存在更小的正文 run（否则只可能整段是标题）。

    相邻的标题 run 合并成一个段落，避免一个标题被样式切碎后拆成多个空行。
    """
    try:
        import docx  # noqa: F401 - 确认依赖存在
    except ImportError:  # pragma: no cover - 可选依赖
        return 0

    document, owned = load_docx(docx_path)
    split = 0
    body = document.element.body
    for paragraph in list(body.findall(f"{_W}p")):
        split += _split_title_runs(paragraph, body)
    if split:
        commit_docx(document, docx_path, owned=owned)
    return split


def _split_title_runs(paragraph, body) -> int:
    """把段落内「明显大于本段正文」的连续 run 拆成独立居中段落；返回拆出的段落数。"""
    runs = paragraph.findall(f"{_W}r")
    if len(runs) < 2:
        return 0
    sizes = [(index, _run_font_size(run), _run_text(run)) for index, run in enumerate(runs)]
    sized = [(size, len(text.strip())) for _, size, text in sizes if size > 0]
    if not sized:
        return 0
    body_size = _weighted_median_size(sized)
    threshold = max(_TITLE_MIN_PT, _TITLE_RATIO * body_size)
    title_indices = [
        index
        for index, size, text in sizes
        if size >= threshold and 2 <= len(text.strip()) <= _TITLE_MAX_CHARS
    ]
    if not title_indices:
        return 0
    if len(title_indices) == len(runs):
        # 整段都是标题字号：只有本段本身很短（就是一条标题）才居中，长段不动。
        text_length = sum(len(text.strip()) for _, _, text in sizes)
        if text_length <= _TITLE_MAX_CHARS:
            _set_alignment(paragraph, "center")
        return 0

    from docx.oxml import OxmlElement

    parent = paragraph.getparent()
    if parent is None:
        return 0
    # 标题应排在原段落之前（PDF 中标题在最上方，发票号/日期在下方右侧）。
    anchor = paragraph
    split_count = 0
    for group in _consecutive_groups(title_indices):
        new_p = OxmlElement("w:p")
        new_pPr = OxmlElement("w:pPr")
        jc = OxmlElement("w:jc")
        jc.set(f"{_W}val", "center")
        new_pPr.append(jc)
        new_p.append(new_pPr)
        for index in group:
            new_p.append(runs[index])
        anchor.addprevious(new_p)
        split_count += 1
    if split_count:
        _remove_leading_tabs(paragraph)
    return split_count


def _consecutive_groups(indices: list[int]) -> list[list[int]]:
    """把 [1,2,5,6,7] 切成 [[1,2],[5,6,7]]。"""
    groups: list[list[int]] = []
    for index in indices:
        if groups and index == groups[-1][-1] + 1:
            groups[-1].append(index)
        else:
            groups.append([index])
    return groups


def _run_text(run) -> str:
    """取 run 的可见文字（``w:t`` 直接子节点）。"""
    text = run.find(f"{_W}t")
    return (text.text or "") if text is not None else ""


def _weighted_median_size(sized: list[tuple[float, int]]) -> float:
    """按字符数加权的字号中位数——正文占比大，标题只有一个 run 时不会被算成正文。"""
    ordered = sorted(sized)
    total = sum(weight for _, weight in ordered) or 1
    running = 0
    for size, weight in ordered:
        running += weight
        if running * 2 >= total:
            return size
    return ordered[-1][0]


def _run_font_size(run) -> float:
    """取 run 的字号（磅）；无显式字号时返回 0。"""
    rPr = run.find(f"{_W}rPr")
    if rPr is None:
        return 0.0
    sz = rPr.find(f"{_W}sz")
    if sz is None:
        return 0.0
    try:
        return int(sz.get(f"{_W}val", "0")) / 2
    except ValueError:
        return 0.0


def _set_alignment(paragraph, value: str) -> None:
    """设置段落对齐方式。"""
    from docx.oxml import OxmlElement

    pPr = paragraph.find(f"{_W}pPr")
    if pPr is None:
        pPr = OxmlElement("w:pPr")
        paragraph.insert(0, pPr)
    jc = pPr.find(f"{_W}jc")
    if jc is None:
        jc = OxmlElement("w:jc")
        pPr.append(jc)
    jc.set(f"{_W}val", value)


def _remove_leading_tabs(paragraph) -> None:
    """删除段落开头的空 run 和 tab run（标题拆出后留下的前导 tab）。"""
    for run in list(paragraph.findall(f"{_W}r")):
        has_text = run.find(f"{_W}t") is not None and (run.find(f"{_W}t").text or "").strip()
        has_tab = run.find(f"{_W}tab") is not None
        if not has_text and has_tab:
            paragraph.remove(run)
        elif has_text or not has_tab:
            break


def restore_degenerate_tables(docx_path: Path | DocumentObject, source_pdf: Path) -> int:
    """把 pdf2docx 退化的无框表格行还原为真实的行列结构，返回替换行数。

    pdf2docx 依赖框线切列，遇到「只有外框、内部无竖线」的表格（电子发票明细表）
    会把整块内容塞进一个横跨全行的单元格，用 ``\\t`` 分隔列、换行分隔行——行列
    结构完全丢失。这里用源 PDF 的文本坐标重建行列，替换退化行。

    流程：
    1. 从源 PDF 按水平框线切「带」，每带用文本坐标重建行列矩阵；
    2. 遍历 DOCX 表格行，找出退化行（单元格横跨全行 + 含多段多 tab）；
    3. 按 y 顺序把退化行与重建出矩阵的带一一对应；
    4. 扩展 tblGrid 到矩阵列数，退化行替换成重建的多行，其余行按比例调 gridSpan。
    """
    try:
        import docx  # noqa: F401 - 确认依赖存在
    except ImportError:  # pragma: no cover - 可选依赖
        return 0

    import pymupdf

    from .pdf_table_rebuild import detect_bands, rebuild_band

    pdf_document = pymupdf.open(str(source_pdf))
    try:
        # 显式按页索引遍历：pymupdf 的 Document 运行时可迭代，但类型存根未声明 __iter__。
        bands = [
            band
            for page_index in range(pdf_document.page_count)
            for band in detect_bands(pdf_document.load_page(page_index))
        ]
    finally:
        pdf_document.close()
    rebuilt = [rebuild_band(band) for band in bands]
    usable = [matrix for matrix in rebuilt if matrix]
    if not usable:
        return 0

    document, owned = load_docx(docx_path)
    replaced = 0
    for table in document.tables:
        replaced += _restore_table(table, usable)
    if replaced:
        commit_docx(document, docx_path, owned=owned)
    return replaced


# ---- 跨页重复表头 ----

# 列名多为名词短语，允许带括号说明（如「在何处参加何种形式（脱产/在职）学习」18 字）；
# 更长且带完整陈述语气的格子通常是表单说明/意见栏，不靠长度单独定罪，但阈值先挡住。
_HEADER_MAX_CELL_CHARS = 20
_HEADER_GROUP_MAX_CHARS = 30
_HEADER_BAD_MARKS = ("。", "！", "？", "；", ";", "!", "?")
# 单层列名表：列名行之后至少 2 行同构（空白模板的空数据行也算，gridSpan 一致即可）。
_HEADER_MIN_SAME_ROWS = 2
# 「分组标题 + 列名」两层表头：列名行之后至少 1 行同构，避免把键值表单的小节标题误标。
_HEADER_GROUP_MIN_SAME_ROWS = 1
# 多级表头最多向上回溯的层数（含列名行），避免把大段短文本叙述块误判成表头。
_HEADER_MAX_LEVELS = 5
# CT_TrPr 中排在 tblHeader 之前的子元素（仅列常见项）；遇到其余元素即插到其前。
_TR_HEADER_BEFORE = {
    "cnfStyle",
    "divId",
    "gridBefore",
    "gridAfter",
    "wBefore",
    "wAfter",
    "cantSplit",
    "trHeight",
}


def restore_repeated_table_headers(docx_path: Path | DocumentObject) -> int:
    """给高置信明细表补跨页重复表头，返回标记/补表头的表数。

    pdf2docx 不写 ``w:tblHeader``，长表在 Word/WPS 里跨页后下一页没有列名；
    跨页时还会把同一张表切成两个独立 Word 表，若续页没有重复表头，第二张表
    首行实际是数据行，不能误标成表头。支持：

    * 单层列名行：首行多列、每格短且单段、无整句标点，其后至少 2 行 gridSpan 同构；
    * 多层表头（2–5 层）：从最细的列名行向上逐层回溯，每层都比下一层更粗（物理单元格
      更少）、短且单段、无整句标点，列名行后至少 1 行同构；列名行与所有分组行一起标记
      ``w:tblHeader``；
    * 续页无重复表头：上一页最后一张表有表头且与下一页开头表同列宽，两页之间只有
      空段/页码，续页首行不是重复表头时，把上一表表头行复制到续页表顶部并标记
      ``w:tblHeader``（原数据行不被误标）。

    键值表单、意见栏、竖排标签表，以及「列名后的数据被整行合并、无同构行」的排版块
    都不标记。Word 仅在表格真正跨页时重复，单页表设置该标记没有可见副作用。
    """
    try:
        import docx  # noqa: F401 - 确认依赖存在
    except ImportError:  # pragma: no cover - 可选依赖
        return 0

    from docx.table import Table

    document, owned = load_docx(docx_path)
    body = document.element.body
    marked = 0
    page = 0
    previous_tbl = None
    previous_page = -1
    previous_headers: list = []
    since_previous: list = []

    for child in list(body):
        if child.tag == f"{_W}sectPr":
            continue
        if child.tag == f"{_W}tbl":
            table = Table(child, document)
            inserted = False
            if (
                previous_tbl is not None
                and page == previous_page + 1
                and previous_headers
                and _between_is_page_furniture(since_previous)
                and _same_table_grid(previous_tbl, child)
                and _continuation_geometry_matches(previous_headers, child)
            ):
                rows = child.findall(f"{_W}tr")
                if rows and not _row_matches_header(rows, previous_headers):
                    inserted = _prepend_header_rows(child, previous_headers)
            if inserted:
                marked += 1
                previous_headers = _leading_header_rows(child)
            elif _mark_repeated_header(table):
                marked += 1
                previous_headers = _leading_header_rows(child)
            else:
                previous_headers = _leading_header_rows(child)
            previous_tbl = child
            previous_page = page
            since_previous = []
            continue
        if previous_tbl is not None:
            since_previous.append(child)
        if _is_page_section_break(child):
            page += 1

    if marked:
        commit_docx(document, docx_path, owned=owned)
    return marked


_PAGE_FURNITURE = re.compile(r"^[\s—–\-_]*\d+[\s—–\-_]*$")


def _is_page_section_break(paragraph) -> bool:
    """段落内嵌分节符是否为真正的换页/换节，排除连续分节与分栏。"""
    if paragraph.tag != f"{_W}p":
        return False
    sect = paragraph.find(f"{_W}pPr/{_W}sectPr")
    if sect is None:
        return False
    kind = sect.find(f"{_W}type")
    return kind is None or kind.get(f"{_W}val") not in {"continuous", "nextColumn"}


def _between_is_page_furniture(children: list) -> bool:
    """两页表格之间只允许空段、页码或分页/分节段，出现正文即不算续表。"""
    for child in children:
        if child.tag != f"{_W}p":
            return False
        text = "".join(node.text or "" for node in child.iter(f"{_W}t")).strip()
        if text and not _PAGE_FURNITURE.match(text):
            return False
    return True


def _table_grid_widths(tbl) -> tuple[int, ...]:
    grid = tbl.find(f"{_W}tblGrid")
    if grid is None:
        return ()
    widths = []
    for column in grid.findall(f"{_W}gridCol"):
        try:
            widths.append(int(column.get(f"{_W}w", "0") or 0))
        except ValueError:
            widths.append(0)
    return tuple(widths)


def _same_table_grid(previous_tbl, current_tbl) -> bool:
    """续页表判定要求列数相同、列宽一致（容差 5%，兼容分页像素取整）。"""
    left = _table_grid_widths(previous_tbl)
    right = _table_grid_widths(current_tbl)
    if left and right:
        if len(left) != len(right):
            return False
        for a, b in zip(left, right, strict=True):
            tolerance = max(20, int(max(abs(a), abs(b)) * 0.05))
            if abs(a - b) > tolerance:
                return False
        return True
    prev_rows = previous_tbl.findall(f"{_W}tr")
    cur_rows = current_tbl.findall(f"{_W}tr")
    if not prev_rows or not cur_rows:
        return False
    return len(prev_rows[0].findall(f"{_W}tc")) == len(cur_rows[0].findall(f"{_W}tc"))


def _continuation_geometry_matches(header_rows: list, current_tbl) -> bool:
    """续页首行单元格结构要与表头最细一层列名行同构。"""
    rows = current_tbl.findall(f"{_W}tr")
    if not rows or not header_rows:
        return False
    return _row_grid_spans(rows[0]) == _row_grid_spans(header_rows[-1])


def _leading_header_rows(tbl) -> list:
    rows = tbl.findall(f"{_W}tr")
    flagged = []
    for row in rows:
        if row.find(f"{_W}trPr/{_W}tblHeader") is None:
            break
        flagged.append(row)
    return flagged


def _row_text_signature(row) -> tuple[str, ...]:
    return tuple(re.sub(r"\s+", "", _cell_text(tc)).lower() for tc in row.findall(f"{_W}tc"))


def _row_matches_header(rows: list, header_rows: list) -> bool:
    """续页首行是否已经是上一页表头（源 PDF 自己重复了表头）。"""
    if not rows or not header_rows:
        return False
    return any(
        _row_text_signature(rows[0]) == _row_text_signature(header) for header in header_rows
    )


def _prepend_header_rows(tbl, header_rows: list) -> bool:
    """把上一页表头行复制到续表顶部并标记 tblHeader，返回是否插入。"""
    import copy

    first = tbl.find(f"{_W}tr")
    if first is None or not header_rows:
        return False
    for header in header_rows:
        clone = copy.deepcopy(header)
        if clone.find(f"{_W}trPr/{_W}tblHeader") is None:
            _insert_header_flag(clone)
        first.addprevious(clone)
    return True


def _row_grid_spans(tr) -> tuple[int, ...]:
    spans = []
    for tc in tr.findall(f"{_W}tc"):
        node = tc.find(f"{_W}tcPr/{_W}gridSpan")
        spans.append(int(node.get(f"{_W}val")) if node is not None else 1)
    return tuple(spans)


def _header_cell_ok(tc, max_chars: int) -> bool:
    text = _cell_text(tc)
    if not text or len(text) > max_chars:
        return False
    # 表头通常只有一段；多段往往是「姓/名」竖排标签拼在同一合并格里。
    if len(tc.findall(f"{_W}p")) > 1:
        return False
    return not any(mark in text for mark in _HEADER_BAD_MARKS)


def _looks_like_column_header(tr) -> bool:
    """多列短文本列名行：≥2 个物理单元格，每格非空、单段、无整句标点。"""
    cells = tr.findall(f"{_W}tc")
    if len(cells) < 2:
        return False
    return all(_header_cell_ok(tc, _HEADER_MAX_CELL_CHARS) for tc in cells)


def _looks_like_group_band(tr, finer_cell_count: int) -> bool:
    """列名上方的分组标题行：单元格数不多于下一层、短且单段。

    多级表头允许两层分组键数量相同（如「上半年/下半年」下再分「一季度/三季度」），
    因此不强制严格变少；但仍要求每格短、单段、无整句标点，并依赖下方同构数据行兜底。
    """
    cells = tr.findall(f"{_W}tc")
    if not cells or len(cells) > finer_cell_count:
        return False
    return all(_header_cell_ok(tc, _HEADER_GROUP_MAX_CHARS) for tc in cells)


def _insert_header_flag(tr) -> None:
    tr_pr = tr.get_or_add_trPr()
    node = tr_pr.makeelement(f"{_W}tblHeader", {f"{_W}val": "true"})
    for child in tr_pr:
        local = child.tag.split("}", 1)[-1]
        if local not in _TR_HEADER_BEFORE:
            child.addprevious(node)
            return
    tr_pr.append(node)


def _mark_repeated_header(table) -> bool:
    rows = table._tbl.findall(f"{_W}tr")
    if len(rows) < 3:
        return False
    # 幂等：表头总是从第一行开始连续标记，首行已有标记即视为处理过。
    if rows[0].find(f"{_W}trPr/{_W}tblHeader") is not None:
        return False

    # 从可能的列名行由浅入深查找：索引 0 是单层表头；索引 1 是「分组 + 列名」两层；
    # 更大索引对应 3–5 层多级表头。必须能一路向上回溯到首行才接受，避免从半截
    # 数据行误认表头。
    max_header_index = min(len(rows) - 2, _HEADER_MAX_LEVELS - 1)
    for header_index in range(max_header_index + 1):
        if not _looks_like_column_header(rows[header_index]):
            continue
        signature = _row_grid_spans(rows[header_index])
        same = sum(1 for tr in rows[header_index + 1 :] if _row_grid_spans(tr) == signature)
        min_same = _HEADER_MIN_SAME_ROWS if header_index == 0 else _HEADER_GROUP_MIN_SAME_ROWS
        if same < min_same:
            continue
        if header_index > 0 and not all(
            _looks_like_group_band(
                rows[index],
                len(rows[index + 1].findall(f"{_W}tc")),
            )
            for index in range(header_index)
        ):
            continue
        for row in rows[: header_index + 1]:
            _insert_header_flag(row)
        return True
    return False


def _restore_table(table, rebuilt_bands: list[list[list[str]]]) -> int:
    """替换单张表里的退化行；返回替换的行数。"""
    rows = list(table.rows)
    column_count = len(table.columns)
    degenerate_indices = [
        index for index, row in enumerate(rows) if _row_is_degenerate(row, column_count)
    ]
    if not degenerate_indices:
        return 0

    # 退化行按 y 顺序与检测出的带一一对应。覆盖不足（多为整段叙述/填写区被
    # 误判成明细行）的带不替换，但仍消耗一个带位，避免后续行整体错位。
    candidates: list[tuple[object, list[list[str]]]] = []
    band_cursor = 0
    for row_index in degenerate_indices:
        if band_cursor >= len(rebuilt_bands):
            break
        matrix = rebuilt_bands[band_cursor]
        band_cursor += 1
        if _matrix_covers_row(rows[row_index], matrix):
            candidates.append((rows[row_index], matrix))

    if not candidates:
        # 没有一行真要替换时绝不能动 tblGrid / gridSpan：否则会把原本正常、
        # 只是含多行文本合并格的表单按无关带的列数重排（跨页评审表 A/B 实测）。
        return 0

    # 目标列数只取本表实际采用矩阵的最大值，不使用跨表/跨页的全局最大列。
    target_columns = max(len(line) for _row, matrix in candidates for line in matrix)
    if target_columns > column_count:
        _expand_grid(table, target_columns, column_count)
        _rescale_spans(table, target_columns, column_count)

    replaced = 0
    for row, matrix in candidates:
        _replace_degenerate_row(table, row, matrix, target_columns)
        replaced += 1
    return replaced


def _content_chars(text: str) -> str:
    """只保留实义字符（中日韩 + 字母 + 数字），忽略空白与标点。"""
    return "".join(
        char
        for char in text
        if char.isdigit() or ("a" <= char.lower() <= "z") or "\u4e00" <= char <= "\u9fff"
    )


def _matrix_covers_row(row, matrix: list[list[str]], threshold: float = 0.85) -> bool:
    """重建矩阵是否覆盖了原行的实义字符，避免还原结构时丢文字。"""
    from collections import Counter

    # 直接取行内 tc：gridSpan 单元格在 row.cells 里会重复出现，会把覆盖度算低。
    tcs = row._tr.findall(f"{_W}tc")
    row_chars = _content_chars("".join(_cell_text(tc) for tc in tcs))
    if not row_chars:
        return True
    matrix_chars = Counter(_content_chars("".join("".join(line) for line in matrix)))
    covered = sum(min(count, matrix_chars[char]) for char, count in Counter(row_chars).items())
    return covered / len(row_chars) >= threshold


def _row_is_degenerate(row, column_count: int) -> bool:
    """行是否退化：只有一个横跨全行的 tc，且含多段多 tab。"""
    tcs = row._tr.findall(f"{_W}tc")
    if len(tcs) != 1:
        return False
    tc = tcs[0]
    tcPr = tc.find(f"{_W}tcPr")
    span = 1
    if tcPr is not None:
        grid_span = tcPr.find(f"{_W}gridSpan")
        if grid_span is not None:
            try:
                span = int(grid_span.get(f"{_W}val", "1"))
            except ValueError:
                span = 1
    if span < column_count:
        return False
    tab_count = len(tc.findall(f".//{_W}tab"))
    paragraph_count = len(tc.findall(f"{_W}p"))
    # 退化特征：单 tc 横跨全行 + 至少 2 个 tab（多列内容）+ 至少 2 段（多行内容）。
    return tab_count >= 2 and paragraph_count >= 2


def _expand_grid(table, target_columns: int, current_columns: int) -> None:
    """把 tblGrid 从 current_columns 列扩展到 target_columns 列。"""
    tbl = table._tbl
    grid = tbl.find(f"{_W}tblGrid")
    if grid is None:
        return
    cols = grid.findall(f"{_W}gridCol")
    if not cols:
        return
    total = sum(int(col.get(f"{_W}w", "0") or 0) for col in cols)
    new_width = max(total // target_columns, 100)
    for col in cols:
        col.set(f"{_W}w", str(new_width))
    from docx.oxml import OxmlElement

    for _ in range(target_columns - current_columns):
        col = OxmlElement("w:gridCol")
        col.set(f"{_W}w", str(new_width))
        grid.append(col)


def _rescale_spans(table, target_columns: int, current_columns: int) -> None:
    """按新列数等比例调整所有行的 gridSpan，使每行列数之和等于 target_columns。"""
    ratio = target_columns / current_columns
    for row in table.rows:
        tcs = row._tr.findall(f"{_W}tc")
        spans: list[int] = []
        for tc in tcs:
            tcPr = tc.find(f"{_W}tcPr")
            old = 1
            if tcPr is not None:
                grid_span = tcPr.find(f"{_W}gridSpan")
                if grid_span is not None:
                    try:
                        old = int(grid_span.get(f"{_W}val", "1"))
                    except ValueError:
                        old = 1
            spans.append(max(round(old * ratio), 1))
        # 修正四舍五入误差：把差值补到最大的那个 span 上。
        diff = target_columns - sum(spans)
        if diff != 0 and spans:
            biggest = spans.index(max(spans))
            spans[biggest] = max(spans[biggest] + diff, 1)
        for tc, span in zip(tcs, spans, strict=True):
            if span == 1:
                continue
            tcPr = tc.find(f"{_W}tcPr")
            if tcPr is None:
                from docx.oxml import OxmlElement

                tcPr = OxmlElement("w:tcPr")
                tc.insert(0, tcPr)
            grid_span = tcPr.find(f"{_W}gridSpan")
            if grid_span is None:
                from docx.oxml import OxmlElement

                grid_span = OxmlElement("w:gridSpan")
                tcPr.append(grid_span)
            grid_span.set(f"{_W}val", str(span))


def _replace_degenerate_row(table, row, matrix: list[list[str]], column_count: int) -> None:
    """把退化行替换成重建矩阵的多行。"""
    tr = row._tr
    parent = tr.getparent()
    if parent is None:
        return
    anchor = tr
    for line in matrix:
        new_tr = _build_row(line, column_count)
        anchor.addnext(new_tr)
        anchor = new_tr
    parent.remove(tr)


def _build_row(cells: list[str], column_count: int) -> object:
    """构建一个 w:tr，每列一个 tc；cells 不足时尾部补空 tc。"""
    from docx.oxml import OxmlElement

    tr = OxmlElement("w:tr")
    for index in range(column_count):
        text = cells[index] if index < len(cells) else ""
        tc = OxmlElement("w:tc")
        tcPr = OxmlElement("w:tcPr")
        tc.append(tcPr)
        p = OxmlElement("w:p")
        if text:
            run = OxmlElement("w:r")
            t = OxmlElement("w:t")
            t.text = xml_safe(text)
            t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
            run.append(t)
            p.append(run)
        tc.append(p)
        tr.append(tc)
    return tr
