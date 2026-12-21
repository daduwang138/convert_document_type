"""固定版式公式还原：数学字体比例判定、OMML 候选与上下标/行内片段改写。

从 ``docx_layout_fidelity`` 拆出；对外仍由该模块门面 re-export。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from ..docx_session import commit_docx, load_docx
from ..xml_text import xml_safe
from .docx_formula_text import (
    _INLINE_PROSE_REJECT_WORDS,
    _INLINE_PROSE_WORD_RE,
    _formula_signature,
    _inline_math_spans,
    _is_plain_run_paragraph,
    _looks_like_prose,
    _visible_omml_text,
)

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查
    from docx.document import Document as DocumentObject


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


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

    from ..omml import latex_to_omml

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

    from ..omml import latex_to_omml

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
