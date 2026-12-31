"""P1-05 文字行合并为段落（基于 P1-03 CharBox 与 P1-04 Region.lines 的纯规则库）。

规则依据（与待办清单 P1-05 一致，并兼容 OCR 估算字号与悬挂缩进列表）：
- 字体/字号（忽略行内数学符号的少量字号变化，OCR 估算字号放宽阈值）、粗体切换；
- 基线行距与相邻行垂直间距突变（相对区域典型行距）；
- 左边缘对齐（由较宽行的众数左边界估计栏左缘）、首行缩进（相对栏左缘缩进）与
  悬挂缩进（比正文左缘外凸的行起点视为新条目）；
- 上一行是否占满行宽（相对栏右缘的缺额），结合上一行末尾句读标点与当前行缩进判断段落结束；
- 行首列表/编号标记与目录点线各自成段；多行居中标题/题注在字号与水平中心一致时合并。

文本合并（`lines_to_paragraph`）：
- 段内各行直接拼接成连续文本与按样式聚合的 `Run`，不写入任何强制换行（`\n` / `<w:br/>`）；
- 行尾 ASCII 连字符断词处理（优先查文档内未断行词表，缺省与现有 `text_rescue._join` 一致去掉
  行尾连字符）；
- 中文-中文之间不补空格，拉丁-拉丁换行处补单个空格，中文与西文/数字交界统一为单个空格，
  标点前后不残留多余空格。

隔离性：本模块只操作 `document_ir.model` 数据对象，不做 IO、不调用 OCR/模型，不接入现有转换路由。
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, replace
from statistics import median
from typing import Any

from .model import (
    Align,
    Box,
    CharBox,
    DocumentModel,
    Evidence,
    Formula,
    Line,
    Page,
    Paragraph,
    ParagraphRole,
    Provenance,
    Region,
    RegionType,
    Run,
    Source,
)
from .regions import _BOLD_FONT_RE, _MATH_FONT_RE

__all__ = [
    "group_line_indices",
    "group_lines_into_paragraphs",
    "lines_to_paragraph",
    "merge_document_paragraphs",
    "merge_page_paragraphs",
]

# 句末标点（中西文句读、引号与右括号结尾）。
_SENTENCE_END_RE = re.compile(r"[。！？.!?；;]['\"”’）)】\]》]*$")
# 行内断词连字符：字母 + '-' 后接字母（用于判断跨行单词，不动数学减号或范围连字符）。
_HYPHEN_END_RE = re.compile(r"[A-Za-z][-\u00ad]$")
_LATIN_START_RE = re.compile(r"^[A-Za-z]")
# 项目符号、编号列表项与参考文献编号起始。
_ITEM_START_RE = re.compile(
    r"^\s*(?:[•●○▪▫◦◆◇]\s*|\d{1,2}[、](?!\d)\s*|\d{1,2}\.(?!\d)\s+(?=[A-Za-z\u4e00-\u9fff])|"
    r"\d{1,2}[)）]\s*|[（(]\d{1,2}[)）]\s*|[（(][一二三四五六七八九十]{1,3}[)）]\s*|\[\d{1,3}\]\s*(?=\D)|[①-⑳])"
)
# 章节编号（如 1.2 标题、一、二、第一章）起行，优先视为新块边界。
_SECTION_START_RE = re.compile(
    r"^\s*(?:第[一二三四五六七八九十百千万\d]{1,10}[章节篇部]|[一二三四五六七八九十]{1,3}[、．.]|"
    r"\d{1,2}(?:\.\d{1,2}){1,2}\s+\S)"
)
_FONT_SUBSET_RE = re.compile(r"^[A-Z]{6}\+")
_FONT_STYLE_TAIL_RE = re.compile(
    r"[-_, ]?(bolditalic|boldoblique|bold|italic|oblique|regular|regu|semibold|medium|medi|light|roman|psmt)$",
    re.IGNORECASE,
)
_ITALIC_FONT_RE = re.compile(r"italic|oblique|[-+]it(\b|$)", re.IGNORECASE)
_CJK_PUNCT = "，。；：、！？（）《》〈〉「」『』【】〔〕—…·～“”‘’"


def _is_cjk_char(ch: str) -> bool:
    if not ch:
        return False
    code = ord(ch)
    return (
        (0x2E80 <= code <= 0x2FFF)
        or (0x3000 <= code <= 0x303F)
        or (0x3400 <= code <= 0x4DBF)
        or (0x4E00 <= code <= 0x9FFF)
        or (0xF900 <= code <= 0xFAFF)
        or (0xFE30 <= code <= 0xFE4F)
        or (0xFF00 <= code <= 0xFFEF)
    )


def _is_cjk_punct(ch: str) -> bool:
    return bool(ch) and ch in _CJK_PUNCT


@dataclass(frozen=True)
class _LineInfo:
    index: int
    line: Line
    text: str
    box: Box
    size: float
    size_estimated: bool
    font_base: str
    font_raw: str | None
    bold: bool
    math_ratio: float
    baseline: float
    color: int | None

    @property
    def x0(self) -> float:
        return self.box.x0

    @property
    def x1(self) -> float:
        return self.box.x1

    @property
    def width(self) -> float:
        return self.box.width

    @property
    def center_x(self) -> float:
        return (self.box.x0 + self.box.x1) / 2.0


@dataclass(frozen=True)
class _GroupContext:
    body_size: float
    body_left: float
    right_edge: float
    col_width: float
    pitch: float
    role: ParagraphRole


def _font_base(font: str | None) -> str:
    if not font:
        return ""
    name = _FONT_SUBSET_RE.sub("", font.strip().lower())
    prev = None
    while prev != name:
        prev = name
        name = _FONT_STYLE_TAIL_RE.sub("", name)
    return name.strip("-_ ")


def _line_info(index: int, line: Line) -> _LineInfo | None:
    box = line.box
    text = line.text.strip()
    if box is None or not text or box.width <= 0 or box.height <= 0:
        return None
    visible = [ch for ch in line.chars if not ch.text.isspace()]
    sizes = [float(ch.size) for ch in visible if ch.size and ch.size > 0]
    size = float(median(sizes)) if sizes else box.height
    estimated = any(ch.size_is_estimated for ch in visible)
    fonts = [str(ch.font) for ch in visible if ch.font]
    font_raw = Counter(fonts).most_common(1)[0][0] if fonts else None
    font_bases = Counter(_font_base(f) for f in fonts if _font_base(f))
    font_base = font_bases.most_common(1)[0][0] if font_bases else ""
    bold_chars = sum(1 for ch in visible if ch.font and _BOLD_FONT_RE.search(ch.font))
    bold = bool(fonts) and bold_chars >= len(fonts) * 0.5
    math_chars = sum(1 for ch in visible if ch.font and _MATH_FONT_RE.search(ch.font))
    math_ratio = math_chars / len(visible) if visible else 0.0
    origins = [ch.origin[1] for ch in visible] or [ch.origin[1] for ch in line.chars]
    baseline = float(median(origins)) if origins else box.y1 - 0.2 * size
    colors = Counter(ch.color for ch in visible if ch.color is not None)
    color = colors.most_common(1)[0][0] if colors else None
    return _LineInfo(
        index=index,
        line=line,
        text=text,
        box=box,
        size=size,
        size_estimated=estimated,
        font_base=font_base,
        font_raw=font_raw,
        bold=bold,
        math_ratio=math_ratio,
        baseline=baseline,
        color=color,
    )


def _modal_cluster_value(values: Sequence[tuple[float, float]], tolerance: float) -> float:
    """按权重聚类一组标量，返回最大权重簇的中位数（抗单个离群行干扰）。"""
    if not values:
        return 0.0
    sorted_vals = sorted(values, key=lambda v: v[0])
    clusters: list[list[tuple[float, float]]] = []
    for val, weight in sorted_vals:
        if clusters and val - median(v for v, _ in clusters[-1]) <= tolerance:
            clusters[-1].append((val, weight))
        else:
            clusters.append([(val, weight)])
    best = max(clusters, key=lambda c: sum(w for _, w in c))
    return float(median(v for v, _ in best))


def _build_context(infos: Sequence[_LineInfo], role: ParagraphRole) -> _GroupContext:
    sizes = [inf.size for inf in infos]
    body_size = float(median(sizes))
    # 左边界众数簇按行宽加权：满行（续行）主导左边界，自动忽略少数首行缩进或局部碎片。
    max_w = max(inf.width for inf in infos)
    body_left = _modal_cluster_value(
        [(inf.x0, min(inf.width, max_w) ** 0.5) for inf in infos],
        tolerance=max(2.5, body_size * 0.3),
    )
    right_edge = _modal_cluster_value(
        [(inf.x1, min(inf.width, max_w) ** 0.5) for inf in infos if inf.width >= 0.35 * max_w],
        tolerance=max(3.0, body_size * 0.4),
    )
    if right_edge <= body_left + 10.0:
        right_edge = max(inf.x1 for inf in infos)
    col_width = max(24.0, right_edge - body_left)

    # 典型基线行距：取不超过 2.4 倍正文字号的正基线差中位数，避免跨段落大间距或跨栏跳距。
    deltas = [
        infos[i + 1].baseline - infos[i].baseline
        for i in range(len(infos) - 1)
        if 0 < infos[i + 1].baseline - infos[i].baseline < 2.4 * max(body_size, 1.0)
    ]
    pitch = float(median(deltas)) if deltas else body_size * 1.35
    return _GroupContext(
        body_size=body_size,
        body_left=body_left,
        right_edge=right_edge,
        col_width=col_width,
        pitch=max(3.0, pitch),
        role=role,
    )


def _shortfall(inf: _LineInfo, ctx: _GroupContext) -> float:
    return max(0.0, ctx.right_edge - inf.x1)


def _is_short_line(inf: _LineInfo, ctx: _GroupContext) -> bool:
    return _shortfall(inf, ctx) > max(inf.size * 2.3, ctx.col_width * 0.14)


def _indent_delta(inf: _LineInfo, ctx: _GroupContext) -> float:
    return inf.x0 - ctx.body_left


def _is_list_start(text: str) -> bool:
    return bool(_ITEM_START_RE.match(text)) or bool(_SECTION_START_RE.match(text))


def _is_monospace_font(name: str) -> bool:
    """等宽字体（代码/JSON/终端文本块），行内硬换行常被版面误当成段落结尾。"""
    return any(
        token in name
        for token in ("mono", "courier", "consola", "menlo", "nimbusmon", "cmtt", "typewriter")
    )


def _body_break(prev: _LineInfo, curr: _LineInfo, ctx: _GroupContext) -> tuple[bool, str]:
    """正文/列表/脚注行之间是否切段，并返回简短原因供单测/诊断。"""

    gap = curr.baseline - prev.baseline
    pitch = ctx.pitch
    # 1. 行距与重叠硬约束
    if gap <= 0:
        return True, "baseline_non_increasing"
    min_ratio = (
        0.45 if (curr.size < 0.85 * ctx.body_size or prev.size < 0.85 * ctx.body_size) else 0.62
    )
    if gap < pitch * min_ratio:
        return True, "line_gap_too_small"
    mono_block = (
        prev.font_base == curr.font_base
        and bool(prev.font_base)
        and _is_monospace_font(prev.font_base)
        and gap <= pitch * 2.4
    )
    if mono_block:
        return False, "monospace_block_continuation"
    gap_break_ratio = 1.85
    if _is_list_start(prev.text) or _is_list_start(curr.text):
        gap_break_ratio = 1.65
    if gap > pitch * gap_break_ratio:
        return True, "line_gap_large"

    # 2. 字号/字体族变化（忽略行内数学符号局部字号差，OCR 估算字号放宽）
    est_tol = (
        max(1.8, ctx.body_size * 0.24)
        if (prev.size_estimated or curr.size_estimated)
        else max(0.7, ctx.body_size * 0.085)
    )
    size_diff = abs(curr.size - prev.size)
    if size_diff > est_tol and prev.math_ratio < 0.5 and curr.math_ratio < 0.5:
        return True, "font_size_change"
    if (
        prev.font_base
        and curr.font_base
        and prev.font_base != curr.font_base
        and prev.math_ratio < 0.3
        and curr.math_ratio < 0.3
    ):
        # 西文衬线/无衬线字体切换（如 Times -> Helvetica 独立块）配合缩进或短行才切，避免中英混排字体切换误切。
        cjk_switch = (prev.text and _is_cjk_char(prev.text[-1])) or (
            curr.text and _is_cjk_char(curr.text[0])
        )
        # 同一左缘的连续行（如参考文献悬挂缩进的续表行）或带编号/方括号标记的条目
        # 因斜体/字体子集切换而断开，是字体差异不是新段：交给后续缩进/标记规则判断。
        same_left_edge = abs(curr.x0 - prev.x0) <= max(3.0, ctx.body_size * 0.35)
        marker_edge = _is_list_start(prev.text) or _is_list_start(curr.text)
        if (
            not cjk_switch
            and size_diff <= est_tol
            and not same_left_edge
            and not marker_edge
            and (
                _indent_delta(curr, ctx) > max(5.0, ctx.body_size * 0.6)
                or _is_short_line(prev, ctx)
            )
        ):
            return True, "latin_font_change_with_indent"

    # 3. 目录点线 / 项目符号编号起行：新条目必切；但上一行是条目引导且下一行深缩进无编号则合并由后续规则处理。
    prev_item = _is_list_start(prev.text)
    curr_item = _is_list_start(curr.text)
    curr_indent = _indent_delta(curr, ctx)
    if curr_item and curr_indent <= max(6.0, ctx.body_size * 1.2) + 10.0:
        # 若当前行缩进比上一行正文更深且更像悬挂缩进内的编号副行，仍保持简单：带标记起行独立成段。
        return True, "new_item_marker"

    # 4. 首行缩进：当前行相对正文左边界明显右缩进，且上一行不在同一悬挂缩进位。
    normal_indent_min = max(5.0, ctx.body_size * 0.62)
    normal_indent_max = max(ctx.body_size * 6.0, ctx.col_width * 0.4)
    prev_x0_offset = prev.x0 - ctx.body_left
    curr_indent_start = normal_indent_min <= curr_indent <= normal_indent_max
    prev_was_hanging = prev_item and prev_x0_offset <= max(3.0, ctx.body_size * 0.4)
    if curr_indent_start and not prev_was_hanging and prev_x0_offset <= normal_indent_min * 0.9:
        return True, "first_line_indent"

    # 5. 上一行未占满行宽（右端留白明显）：是段落末尾的最强版面信号之一。
    shortfall = _shortfall(prev, ctx)
    short_strong = shortfall > max(prev.size * 3.2, ctx.col_width * 0.17)
    short_medium = shortfall > max(prev.size * 2.4, ctx.col_width * 0.13)
    ends_sent = bool(_SENTENCE_END_RE.search(prev.text))
    curr_at_left = curr_indent <= normal_indent_min
    if short_strong and (curr_at_left or curr_indent_start or ends_sent):
        return True, "prev_line_short"
    if short_medium and ends_sent:
        return True, "prev_short_sentence_end"

    # 6. 多行居中短块（地址、多行副标题/封面块）中心重合但起点不同且两行都不满宽。
    if _is_short_line(prev, ctx) and _is_short_line(curr, ctx):
        if abs(prev.center_x - curr.center_x) <= 2.5 and abs(curr.x0 - prev.x0) > 3.0:
            return True, "centered_short_lines"

    # 7. 上一行以句末标点结束且当前行行距略大于正常（段间微距 1.25~1.85 倍行距）。
    if (
        ends_sent
        and gap > pitch * 1.22
        and gap <= pitch * gap_break_ratio
        and (curr_at_left or curr_indent_start)
    ):
        return True, "sentence_end_with_paragraph_space"

    return False, "same_paragraph"


def _non_body_break(prev: _LineInfo, curr: _LineInfo, ctx: _GroupContext) -> tuple[bool, str]:
    """标题、图注、页眉页脚、列表等非正文区域的保守段内合并规则。"""
    gap = curr.baseline - prev.baseline
    if gap <= 0 or gap > ctx.pitch * 1.9:
        return True, "non_body_gap"
    tol = max(1.5, ctx.body_size * 0.2) if (prev.size_estimated or curr.size_estimated) else 0.8
    if abs(curr.size - prev.size) > tol or prev.bold != curr.bold:
        return True, "non_body_font_change"
    if ctx.role is ParagraphRole.HEADING:
        # 多行标题合并：左对齐起点接近，或水平中心重合；避免合并相邻两个独立标题。
        left_close = abs(curr.x0 - prev.x0) <= max(4.0, ctx.body_size * 0.5)
        center_close = abs(prev.center_x - curr.center_x) <= 4.0
        if not (left_close or center_close):
            return True, "heading_alignment_split"
        if _SECTION_START_RE.match(curr.text) or _is_list_start(curr.text):
            return True, "heading_new_number"
        return False, "heading_wrap"
    if ctx.role is ParagraphRole.LIST_ITEM:
        # 当前行带新列表标记且起点不明显深于前一行（非条目内深缩进编号副行），视为新列表项。
        if _is_list_start(curr.text) and curr.x0 <= prev.x0 + max(12.0, ctx.body_size * 1.6):
            return True, "list_new_item"
    else:
        # 图注/页眉/页脚区域通常是一个整体块；遇到明显的列表/脚注编号起行才另起一段。
        if _ITEM_START_RE.match(curr.text) and ctx.role is ParagraphRole.FOOTER:
            return True, "footer_new_note"
    return False, "non_body_merge"


def group_line_indices(
    lines: Sequence[Line],
    *,
    role: ParagraphRole = ParagraphRole.BODY,
) -> list[list[int]]:
    """把按阅读顺序给出的文字行索引分成若干段落组（返回原 `lines` 的下标列表）。

    空行、纯空白行会被跳过（不出现在任何组中）；组内与组间顺序保持输入阅读顺序。
    """
    infos: list[_LineInfo] = []
    for idx, line in enumerate(lines):
        inf = _line_info(idx, line)
        if inf is not None:
            infos.append(inf)
    if not infos:
        return []
    ctx = _build_context(infos, role)
    groups: list[list[int]] = [[infos[0].index]]
    prev_info = infos[0]
    for curr_info in infos[1:]:
        if role is ParagraphRole.BODY:
            brk, _ = _body_break(prev_info, curr_info, ctx)
        else:
            brk, _ = _non_body_break(prev_info, curr_info, ctx)
        if brk:
            groups.append([curr_info.index])
        else:
            groups[-1].append(curr_info.index)
        prev_info = curr_info
    return groups


def group_lines_into_paragraphs(
    lines: Sequence[Line],
    *,
    role: ParagraphRole = ParagraphRole.BODY,
) -> list[list[Line]]:
    """`group_line_indices` 的行对象版本，返回按输入顺序分组的 Line 列表。"""
    return [[lines[i] for i in group] for group in group_line_indices(lines, role=role)]


def _char_bold(ch: CharBox) -> bool:
    return bool(ch.font and _BOLD_FONT_RE.search(ch.font))


def _char_italic(ch: CharBox) -> bool:
    return bool(ch.font and _ITALIC_FONT_RE.search(ch.font))


def _clean_piece_text(text: str) -> str:
    """去掉换行控制符并把连续空白压缩为单个半角空格（保留段落可重排性）。"""
    t = text.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    return re.sub(r"\s+", " ", t)


def _join_separator(left: str, right: str) -> tuple[str, bool]:
    """计算两行拼接的分隔符以及左串是否要去掉末尾断词连字符。

    返回 `(separator, strip_left_hyphen)`。
    """
    l_stripped = left.rstrip(" ")
    r_stripped = right.lstrip(" ")
    if not l_stripped or not r_stripped:
        return "", False
    tail = l_stripped[-1]
    head = r_stripped[0]
    # 1. 行尾连字符断词（拉丁字母断词）：去连字符直接相连。
    if _HYPHEN_END_RE.search(l_stripped) and _LATIN_START_RE.match(r_stripped):
        return "", True
    # 2. CJK 标点相邻或一侧为标点时不加空格。
    if _is_cjk_punct(tail) or _is_cjk_punct(head):
        return "", False
    if tail in "([{<《「『【（" or head in ".,;:!?)]}>》」』】）%‰":
        return "", False
    # 3. 同为 CJK 表意文字不加空格；中西文/数字交界加一个半角空格。
    if _is_cjk_char(tail) and _is_cjk_char(head):
        return "", False
    if _is_cjk_char(tail) or _is_cjk_char(head):
        # 中文与西文字母/数字之间补空格；西文标点已经由上面规则处理。
        if tail.isalnum() or head.isalnum():
            return " ", False
        return "", False
    # 4. 两侧都是西文/数字/符号：补一个半角空格连接换行断开的单词。
    return " ", False


def _line_to_styled_chars(line: Line) -> list[tuple[str, tuple[Any, ...]]]:
    """把一行 `CharBox` 转为按连续相同样式聚合的 `(文本, 样式签名)` 序列。

    只去除整行首尾空白；样式切换边界内部的空格（如粗体短语后的词间空格）必须保留。
    """
    chars = list(line.chars)
    while chars and chars[0].text.isspace():
        chars.pop(0)
    while chars and chars[-1].text.isspace():
        chars.pop()
    pieces: list[tuple[str, tuple[Any, ...]]] = []
    for ch in chars:
        if not ch.text:
            continue
        if ch.text in "\r\n\t":
            text = " "
        else:
            text = ch.text
        size_val = round(float(ch.size), 1) if ch.size else None
        key = (ch.font, size_val, _char_bold(ch), _char_italic(ch), ch.color)
        if pieces and pieces[-1][1] == key:
            pieces[-1] = (pieces[-1][0] + text, key)
        else:
            pieces.append((text, key))
    # 合并 piece 内可能存在的多空格（保留单词间单个空格）。
    out: list[tuple[str, tuple[Any, ...]]] = []
    for text, key in pieces:
        cleaned = _clean_piece_text(text)
        if not cleaned:
            continue
        out.append((cleaned, key))
    # 去掉 piece 拼接边界因换行控制符产生的重复空格。
    merged: list[tuple[str, tuple[Any, ...]]] = []
    for text, key in out:
        if merged and merged[-1][0].endswith(" ") and text.startswith(" "):
            text = text.lstrip(" ")
            if not text:
                continue
        if merged and merged[-1][1] == key:
            merged[-1] = (merged[-1][0] + text, key)
        else:
            merged.append((text, key))
    return merged


def _remove_trailing_hyphen(
    pieces: list[tuple[str, tuple[Any, ...]]],
) -> list[tuple[str, tuple[Any, ...]]]:
    out = list(pieces)
    while out and not out[-1][0].strip():
        out.pop()
    if not out:
        return out
    text, key = out[-1]
    new_text = text.rstrip(" ")[:-1]
    out.pop()
    if new_text:
        out.append((new_text, key))
    return out


def _clean_boundary_spaces(text: str) -> str:
    # 句读标点前不留空格、开括号后不留空格（保守处理常见西文标点）。
    t = re.sub(r"\s+([,.;:!?%])", r"\1", text)
    t = re.sub(r"([([（《「『【])\s+", r"\1", t)
    return t


def lines_to_paragraph(
    lines: Sequence[Line],
    *,
    page: int,
    role: ParagraphRole = ParagraphRole.BODY,
    body_left: float | None = None,
    left_edge: float | None = None,
    prev_last_baseline: float | None = None,
) -> Paragraph:
    """把同一逻辑段落的若干 `Line` 合并为一个无强制换行的 `Paragraph` 块。"""
    non_empty = [ln for ln in lines if ln.box is not None and ln.text.strip()]
    if not non_empty:
        box = lines[0].box if lines and lines[0].box is not None else Box(0, 0, 0, 0)
        return Paragraph(
            runs=(),
            provenance=Provenance(
                page=page, box=box, source=Source.TEXT_LAYER, evidence=Evidence.RULE, confidence=0.0
            ),
            role=role,
        )
    p_box = non_empty[0].box
    assert p_box is not None
    for ln in non_empty[1:]:
        assert ln.box is not None
        p_box = p_box.union(ln.box)

    sources = [ch.source for ln in non_empty for ch in ln.chars]
    src = Source.OCR if sources.count(Source.OCR) > len(sources) / 2 else Source.TEXT_LAYER
    confs = [ch.confidence for ln in non_empty for ch in ln.chars if ch.confidence is not None]
    confidence = (
        round(sum(confs) / len(confs), 4) if confs else (0.9 if src is Source.TEXT_LAYER else 0.7)
    )

    # 拼所有行的 styled pieces，并记录行边界插入分隔符的位置。
    line_pieces: list[list[tuple[str, tuple[Any, ...]]]] = [
        _line_to_styled_chars(ln) for ln in non_empty
    ]
    pieces: list[tuple[str, tuple[Any, ...]]] = []
    for lp in line_pieces:
        if not lp:
            continue
        if not pieces:
            pieces.extend(lp)
            continue
        left_text = "".join(t for t, _ in pieces).rstrip(" ")
        right_text = "".join(t for t, _ in lp).lstrip(" ")
        sep, strip_hyph = _join_separator(left_text, right_text)
        if strip_hyph:
            pieces = _remove_trailing_hyphen(pieces)
        if sep:
            last_t, last_k = pieces[-1]
            if not last_t.endswith(" "):
                pieces[-1] = (last_t + sep, last_k)
        for text, key in lp:
            text_clean = text.lstrip(" ") if not pieces or pieces[-1][0].endswith(" ") else text
            if not text_clean:
                continue
            if pieces and pieces[-1][1] == key:
                pieces[-1] = (pieces[-1][0] + text_clean, key)
            else:
                pieces.append((text_clean, key))

    runs = [
        Run(
            text=_clean_boundary_spaces(text),
            font=key[0],
            size=key[1],
            bold=bool(key[2]),
            italic=bool(key[3]),
            color=key[4],
        )
        for text, key in pieces
    ]
    # 首末 run 去首尾空格后再清理相邻相同样式 run，去掉全空 run。
    runs_list = list(runs)
    if runs_list:
        runs_list[0] = replace(runs_list[0], text=runs_list[0].text.lstrip(" "))
        runs_list[-1] = replace(runs_list[-1], text=runs_list[-1].text.rstrip(" "))
    final_runs: list[Run] = []
    for r in runs_list:
        if not r.text:
            continue
        if final_runs and (
            final_runs[-1].font,
            final_runs[-1].size,
            final_runs[-1].bold,
            final_runs[-1].italic,
            final_runs[-1].color,
        ) == (
            r.font,
            r.size,
            r.bold,
            r.italic,
            r.color,
        ):
            prev_r = final_runs.pop()
            final_runs.append(replace(prev_r, text=prev_r.text + r.text))
        else:
            final_runs.append(r)

    # 计算左参考线、首行缩进、行距、对齐。
    left_ref = body_left if body_left is not None else left_edge
    first_x0 = p_box.x0
    if left_ref is None:
        # 以本段最左行为基准（或后续由外层传入栏左缘）。
        left_ref = min(ln.box.x0 for ln in non_empty if ln.box is not None)
    indent = (
        max(0.0, first_x0 - left_ref)
        if role in (ParagraphRole.BODY, ParagraphRole.LIST_ITEM)
        else 0.0
    )

    baselines: list[float] = []
    centers: list[float] = []
    x1s: list[float] = []
    for ln in non_empty:
        assert ln.box is not None
        origins = [ch.origin[1] for ch in ln.chars if not ch.text.isspace()]
        baselines.append(float(median(origins)) if origins else ln.box.y1)
        centers.append((ln.box.x0 + ln.box.x1) / 2.0)
        x1s.append(ln.box.x1)
    deltas = [b - a for a, b in zip(baselines, baselines[1:], strict=False) if b - a > 1.0]
    line_spacing = round(float(median(deltas)), 2) if deltas else None
    line_sizes = [float(ch.size) for ln in non_empty for ch in ln.chars if ch.size and ch.size > 0]
    default_pitch = float(median(line_sizes)) if line_sizes else 12.0
    space_before = None
    if prev_last_baseline is not None and baselines:
        space_before = round(
            max(0.0, baselines[0] - prev_last_baseline - (line_spacing or default_pitch * 1.3)), 2
        )

    max_right = max(x1s)
    col_span = max(20.0, max_right - left_ref)
    full_count = sum(1 for x in x1s if max_right - x <= max(12.0, col_span * 0.15))
    center_spread = (max(centers) - min(centers)) if centers else 0.0
    x0_spread = max(ln.box.x0 for ln in non_empty if ln.box is not None) - min(
        ln.box.x0 for ln in non_empty if ln.box is not None
    )
    first_size = (
        float(non_empty[0].chars[0].size)
        if non_empty[0].chars and non_empty[0].chars[0].size
        else 10.0
    )
    min_x0 = min(ln.box.x0 for ln in non_empty if ln.box is not None)
    right_aligned_block = (
        indent > max(8.0, first_size)
        and all(ln.box and max_right - ln.box.x1 <= max(15.0, col_span * 0.15) for ln in non_empty)
        and abs(first_x0 - min_x0) < 3.0
    )
    if len(non_empty) >= 2 and center_spread <= 3.5 and x0_spread > 4.0:
        align = Align.ALIGN_CENTER
    elif len(non_empty) >= 3 and full_count >= len(non_empty) - 1:
        align = Align.ALIGN_JUSTIFY
    elif right_aligned_block:
        align = Align.ALIGN_RIGHT
    else:
        align = Align.ALIGN_LEFT

    level = 1 if role is ParagraphRole.HEADING else 0
    return Paragraph(
        runs=tuple(final_runs),
        provenance=Provenance(
            page=page, box=p_box, source=src, evidence=Evidence.RULE, confidence=confidence
        ),
        role=role,
        level=level,
        list_level=0,
        align=align,
        indent=round(indent, 2),
        space_before=space_before,
        line_spacing=line_spacing,
    )


def _role_for_region(region_type: RegionType) -> ParagraphRole | None:
    return {
        RegionType.BODY: ParagraphRole.BODY,
        RegionType.TITLE: ParagraphRole.HEADING,
        RegionType.CAPTION: ParagraphRole.CAPTION,
        RegionType.LIST: ParagraphRole.LIST_ITEM,
        RegionType.HEADER: ParagraphRole.HEADER,
        RegionType.FOOTER: ParagraphRole.FOOTER,
        RegionType.FOOTNOTE: ParagraphRole.FOOTNOTE,
    }.get(region_type)


def _lines_baseline(line: Line) -> float:
    origins = [ch.origin[1] for ch in line.chars if not ch.text.isspace()]
    if origins:
        return float(median(origins))
    box = line.box
    return box.y1 - box.height * 0.2 if box is not None else 0.0


def merge_page_paragraphs(
    page: Page,
    *,
    merge_cross_region: bool = True,
) -> Page:
    """把一页中的文字区域行合并为段落/公式块，返回新的 `Page`（不修改入参）。

    每个输出区域只承载一个 `block`（段落或公式），因此多段正文区域会被拆成多个
    `Region(type=BODY, block=Paragraph(...))`，保持 `Page.regions` 阅读顺序、几何框并集与来源行。
    表格、图片、印章、手写、未判定区域原样保留。
    """
    regions = list(page.regions)
    out_regions: list[Region] = []
    i = 0

    while i < len(regions):
        r = regions[i]
        if r.type is RegionType.FORMULA:
            lines = [ln for ln in r.lines if ln.box is not None and ln.text.strip()]
            if lines:
                box = lines[0].box
                assert box is not None
                for ln in lines[1:]:
                    assert ln.box is not None
                    box = box.union(ln.box)
                text = "\n".join(ln.text.strip() for ln in lines)
                src = (
                    Source.OCR
                    if any(ch.source is Source.OCR for ln in lines for ch in ln.chars)
                    else Source.TEXT_LAYER
                )
                fblock = Formula(
                    text=text,
                    provenance=Provenance(
                        page=page.index,
                        box=box,
                        source=src,
                        evidence=r.evidence,
                        confidence=r.confidence,
                    ),
                    display=True,
                )
                out_regions.append(
                    replace(
                        r,
                        box=box,
                        block=fblock,
                        lines=tuple(lines),
                        reasons=r.reasons + ("P1-05 独立公式区域生成 Formula 块",),
                    )
                )
            else:
                out_regions.append(r)
            i += 1
            continue

        role = _role_for_region(r.type)
        if role is None:
            out_regions.append(r)
            i += 1
            continue

        # 收集同一区域（以及可选的相邻同类 BODY 区域，仅在前一末行基本满宽且行距正常时连接）的行。
        pool_lines: list[Line] = list(r.lines)
        j = i + 1
        if merge_cross_region and r.type is RegionType.BODY:
            while (
                j < len(regions)
                and regions[j].type is RegionType.BODY
                and len(pool_lines) >= 1
                and len(regions[j].lines) >= 1
            ):
                last_ln = pool_lines[-1]
                first_next = regions[j].lines[0]
                if last_ln.box is None or first_next.box is None:
                    break
                p_size = median(
                    [ch.size for ch in last_ln.chars if ch.size and ch.size > 0] or [10.0]
                )
                pitch_ref = p_size * 1.35
                gap = first_next.box.y0 - last_ln.box.y1
                baseline_gap = _lines_baseline(first_next) - _lines_baseline(last_ln)
                width_used = last_ln.box.width / max(1.0, r.box.width)
                left_shift = first_next.box.x0 - r.box.x0
                # 只有前一段末尾在行内排满（宽度占比高）、下一段首行无首行缩进且行距接近时才跨区续接。
                if (
                    width_used >= 0.86
                    and -pitch_ref * 0.5 <= gap <= pitch_ref * 0.75
                    and baseline_gap <= pitch_ref * 1.75
                    and abs(left_shift) <= max(6.0, p_size * 0.6)
                ):
                    pool_lines.extend(regions[j].lines)
                    j += 1
                else:
                    break

        groups = group_line_indices(pool_lines, role=role)
        # 参考左边界：本组池内满宽行左缘的众数（用于首行缩进字段）。
        boxes = [ln.box for ln in pool_lines if ln.box is not None and ln.text.strip()]
        if boxes:
            min_x0 = min(b.x0 for b in boxes)
            left_cands = [
                b.x0 for b in boxes if b.x0 <= min_x0 + max(6.0, ctx_size(pool_lines) * 1.2)
            ]
            left_ref = float(median(left_cands))
        else:
            left_ref = r.box.x0

        # 段前距参考上一条输出区域末行的基线（同一类型且垂直相邻时）。
        prev_block_base: float | None = None
        if out_regions and out_regions[-1].type is r.type and out_regions[-1].lines:
            last_prev_box = out_regions[-1].box
            first_pool_box = pool_lines[0].box if pool_lines[0].box is not None else r.box
            pitch_est = ctx_size(pool_lines) * 1.4
            vertical_gap = first_pool_box.y0 - last_prev_box.y1
            if -pitch_est <= vertical_gap <= pitch_est * 2.5:
                prev_block_base = _lines_baseline(out_regions[-1].lines[-1])

        last_base_for_next: float | None = prev_block_base
        for group in groups:
            g_lines = tuple(pool_lines[k] for k in group)
            para = lines_to_paragraph(
                g_lines,
                page=page.index,
                role=role,
                body_left=left_ref,
                prev_last_baseline=last_base_for_next,
            )
            reasons = tuple(
                dict.fromkeys((*r.reasons, f"P1-05 段落合并：{len(g_lines)} 行合并为 1 段"))
            )[:12]
            out_regions.append(
                Region(
                    type=r.type,
                    box=para.provenance.box,
                    evidence=r.evidence,
                    confidence=para.provenance.confidence,
                    block=para,
                    reasons=reasons,
                    lines=g_lines,
                )
            )
            last_base_for_next = _lines_baseline(g_lines[-1]) if g_lines else None
        i = j

    return Page(
        index=page.index,
        width=page.width,
        height=page.height,
        regions=tuple(out_regions),
        kind=page.kind,
        columns=page.columns,
    )


def ctx_size(lines: Sequence[Line]) -> float:
    sizes = [float(ch.size) for ln in lines for ch in ln.chars if ch.size and ch.size > 0]
    return float(median(sizes)) if sizes else 10.5


def merge_document_paragraphs(
    document: DocumentModel,
    *,
    merge_cross_region: bool = True,
) -> DocumentModel:
    """对整份 `DocumentModel` 逐页执行段落合并（纯函数，原对象不变）。"""
    pages = tuple(
        merge_page_paragraphs(p, merge_cross_region=merge_cross_region) for p in document.pages
    )
    return replace(document, pages=pages)
