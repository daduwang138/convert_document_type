"""P1-06 标题层级与列表识别：把标题级别和列表层级写入文档模型段落属性。

判定依据与优先级（对应 ``GLM_todolist_1228.md`` P1-06）：
1. PDF 自带大纲（由调用方把 PyMuPDF ``get_toc(simple=False)`` 结果作为纯数据 ``raw_toc`` 传入）；
2. 目录页条目（识别含点线/页码的目录页行，按目录缩进与编号推断层级后匹配正文标题）；
3. 编号规律（``第X章``/``第X节``/``一、``/``（一）``/``1``/``1.1``/``1.1.1``/罗马数字与字母编号等）；
4. 相对正文的字号、粗体与几何特征（用于无编号标题与歧义项的层级/类别裁定）。

设计边界：
- 核心函数只接收纯数据（``Page`` / ``DocumentModel`` / ``OutlineItem`` / ``TocEntry``），不做文件 IO，
  不导入 PyMuPDF，方便单测与在 OCR 版面上复用。
- 统一写 ``Paragraph`` 到 ``Region.block``：标题 ``role=HEADING, level=k``（1 起），
  列表项 ``role=LIST_ITEM, list_level=k``（0 起），保留原始项目符号/编号前缀文本，
  ``Region.lines`` 更新为对应行集合。``list_blocks_on_page`` 提供连续列表聚合为 ``ListBlock``
  的只读视图，不改变 ``Region.block``。
- 明确不计入「列表项」的项：参考文献 ``[n]`` 条目、专利段号 ``[00xx]``、图/表题注（``图1``/``表2``/
  ``Figure 1``/``Table 1``）。目录页带点线的目录行本身保持 ``BODY``（防止 ``3 方法 ...... 10``
  因前导数字被误当标题）。粗体行内引导短语（后接大量常规字体正文）判为正文。
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from statistics import median
from typing import Any

from .model import (
    Box,
    CharBox,
    DocumentModel,
    Evidence,
    Line,
    ListBlock,
    Page,
    Paragraph,
    ParagraphRole,
    Provenance,
    Region,
    RegionType,
)
from .paragraphs import group_line_indices, lines_to_paragraph
from .regions import _BOLD_FONT_RE

__all__ = [
    "OutlineItem",
    "StructureContext",
    "TocEntry",
    "build_structure_context",
    "classify_document_headings_lists",
    "classify_page_headings_lists",
    "extract_toc_entries",
    "is_toc_page",
    "list_blocks_on_page",
    "outline_items_from_toc",
]

# ---------------------------------------------------------------------------
# 正则与模式定义（全部为通用编号/符号模式，不含任何具体样本文字）
# ---------------------------------------------------------------------------

_CJK_NUM = r"0-9一二三四五六七八九十百零"
_RE_PART = re.compile(rf"^第[{_CJK_NUM}]{{1,8}}篇\s*")
_RE_CHAPTER = re.compile(rf"^第[{_CJK_NUM}]{{1,8}}章\s*")
_RE_SECTION = re.compile(rf"^第[{_CJK_NUM}]{{1,8}}节\s*")
_RE_CN_DUNHAO = re.compile(r"^[一二三四五六七八九十]{1,3}[、.．]\s*")
_RE_CN_PAREN = re.compile(r"^[（(][一二三四五六七八九十]{1,3}[)）]\s*")
# 多级阿拉伯数字编号：1.2 / 1.2.3（后接空格/中文/行尾，防 31.30 截成 31.3+0、0.1308 等小数）
_RE_ARABIC_DOTTED = re.compile(
    r"^(\d{1,2}(?:\s*[.．]\s*\d{1,2}){1,3})\s*[.．]?(?=$|[ \u3000]|[\u4e00-\u9fff])"
)
# 单段阿拉伯编号加英文句点：1. Introduction / 1.引言（点后不能跟数字/句点/百分号，防小数）
_RE_ARABIC_DOT1 = re.compile(r"^(\d{1,2})[.．](?![\d.．%％])\s*(?=\S)")
# 单段阿拉伯编号加空格：1 引言 / 3 Supervised Fine-Tuning（必须有空格）
_RE_ARABIC_SPACE1 = re.compile(r"^(\d{1,2})[ \u3000\xa0]+(?=\S)")
_RE_ARABIC_DUNHAO = re.compile(r"^\d{1,2}、\s*")
_RE_ARABIC_PAREN = re.compile(r"^[（(]\d{1,2}[)）]\s*")
# 罗马数字 1~15（不含 C/L/D/M，避免 C. Cost 等单字母小节编号被当成罗马数字 C=100）
_RE_ROMAN = re.compile(r"^(?:XIII|XIV|XV|XII|XI|VIII|VII|VI|IX|IV|III|II|X|V|I)[.．、]\s+(?=\S)")
_RE_ALPHA = re.compile(r"^([A-Z])[.．、]\s*(?=[A-Za-z\u4e00-\u9fff])")
# 作者姓名续行（参考文献常见）：行首“X.”后跟“姓氏, Y. 名字”格式，如
# “Z. Hatfield-Dodds, D. Hernandez”“A. Elkahky, Z. Ni”“N. Schiefer, and J. Kaplan”。
# 这类行不是字母编号列表项，误判会拆碎参考文献段落。
_RE_AUTHOR_CONTINUATION = re.compile(r"^[A-Z][^\s,;]{1,40}\s*,\s*(?:and\s+)?[A-Z]\.")
_RE_ALPHA_DOTTED = re.compile(
    r"^([A-Z](?:[.．]\d{1,2}){1,3})[.．]?(?=$|[ \u3000]|[\u4e00-\u9fff]|[A-Z])"
)
_FULLWIDTH_TRANS = str.maketrans(
    {chr(ord("０") + i): str(i) for i in range(10)} | {"．": ".", "（": "(", "）": ")"}
)
_RE_HAS_WORD_CHAR = re.compile(r"[A-Za-z\u4e00-\u9fff]")
_RE_MATH_OR_RATIO_LABEL = re.compile(r"^[×*+\-=/%\\]\s*\d")
_RE_PURE_NUM_TOKEN = re.compile(r"^[^\u4e00-\u9fff]{1,20}$")
_RE_SUBFIG_TAG = re.compile(r"^\([a-zA-Z]\)$")
_RE_BULLET = re.compile("^[•●○▪▫◦◆◇■□·∙✓✔⭐※＊*\uf0b7\uf06c\uf0a7\uf0a8]\\s*(?=\\S)")
# 注：\uf0b7 为 Symbol 圆点，\uf06c 为 Wingdings/MT-Extra 实心圆，\uf0a7/\uf0a8 为 Wingdings 方块圆点；
# 刻意不收 \uf03d（Symbol 等号）、\uf0d7（乘号点）等数学符号私用码位。
_RE_DASH_BULLET = re.compile(r"^[-–—]\s+(?=[A-Za-z\u4e00-\u9fff])")
_RE_EMDASH_RUN = re.compile(r"^—{2,}\s*(?=\S)")
_RE_CIRCLED = re.compile(r"^[①-⑳]\s*(?=\S)")
_RE_REF_BRACKET = re.compile(r"^\[\d{1,4}\]\s*")
_RE_CAPTION_PREFIX = re.compile(
    r"^\s*(?:[图表]\s*\d+[a-zA-Z]?(?:\s*[-—–.]\s*\d+)?|"
    r"(?:Figure|Fig\.|Table)\s+\d+[a-zA-Z]?(?:\s*[-—–.]\s*\d+)?)\s*[:：.．|｜\s]",
    re.IGNORECASE,
)
_RE_DOT_LEADER = re.compile(
    r"^(?P<title>.{1,120}?)(?:\s*[.…·•]{2,}\s*|\s*[.．](?:\s*[.．]){2,}\s*|\s{4,})(?P<num>\d{1,4})\s*$"
)
_RE_TOC_TITLE = re.compile(r"^(?:目\s*录|Contents|CONTENTS)$", re.IGNORECASE)
_RE_SENT_END = re.compile(r"[。！？.!?；;]['\"”’）)】\]》]*$")
_RE_CLAUSE_END = re.compile(r"[，,；;、]['\"”’）)】\]》]*$")
_RE_COLON_END = re.compile(r"[:：]$")
# 编号后紧跟度量单位的典型中文词（“1.5 个百分点”中的 1.5 是小数而非小节号）
_UNIT_AFTER_NUM_RE = re.compile(
    r"^(?:个百分点|基点|亿元|万元|千万元|万亿|个月|年|月|日|天|倍|元|吨|公里|米|厘米|毫米|千克|公斤"
    r"|(?:mm|cm|km|nm|kg|mg|ms|GHz|MHz|MB|GB)(?![A-Za-z])|%|％)"
)

_SPECIAL_HEADING_EXACT = frozenset(
    {
        "摘要",
        "abstract",
        "关键词",
        "关键字",
        "keywords",
        "目录",
        "contents",
        "引言",
        "绪论",
        "前言",
        "结论",
        "总结",
        "总结与展望",
        "结论与展望",
        "讨论",
        "相关工作",
        "参考文献",
        "参考资料",
        "致谢",
        "附录",
        "background",
        "related work",
        "introduction",
        "conclusion",
        "conclusions",
        "references",
        "acknowledgements",
        "acknowledgments",
    }
)
_SPECIAL_HEADING_PREFIX_RE = re.compile(r"^附录\s*[A-Z一二三四五六七八九十\d]")
_SPECIAL_HEADING_APPENDIX_RE = re.compile(r"^appendix\s+[A-Z0-9](?:[.．\s]|$)", re.IGNORECASE)

_TEXT_REGION_TYPES = frozenset({RegionType.TITLE, RegionType.BODY, RegionType.LIST})


# ---------------------------------------------------------------------------
# 纯数据结构
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class OutlineItem:
    """PDF 自带大纲的一条书签（扁平化，page_index 为 0-based，未知页码为 -1）。"""

    level: int
    title: str
    page_index: int
    y: float | None = None


@dataclass(frozen=True)
class TocEntry:
    """目录页上解析出的一条目录项。"""

    title: str
    page_num: int | None
    level: int
    x0: float | None = None
    raw_text: str = ""


@dataclass(frozen=True)
class StructureContext:
    """整篇文档共享的版式与层级上下文。"""

    body_size: float
    col_width: float
    body_left: float
    has_chapter: bool = False
    has_part: bool = False
    has_cn_dunhao: bool = False
    has_roman_num: bool = False
    outline: tuple[OutlineItem, ...] = ()
    toc_entries: tuple[TocEntry, ...] = ()
    toc_lookup: Mapping[str, TocEntry] = field(default_factory=dict)
    heading_sizes: tuple[tuple[float, int], ...] = ()  # (中位字号, 层级) 按字号从大到小
    running_texts: frozenset[str] = frozenset()
    # 稀疏短页的大字号主标题守卫（语义模型渲染链路启用；P1-06/P1-07 冻结口径默认关闭）
    relaxed_sparse_title: bool = False

    def __post_init__(self) -> None:
        if not self.toc_lookup and self.toc_entries:
            lookup: dict[str, TocEntry] = {}
            for entry in self.toc_entries:
                lookup.setdefault(_norm_key(entry.title), entry)
            object.__setattr__(self, "toc_lookup", lookup)


@dataclass(frozen=True)
class _Marker:
    kind: str
    label: str  # 去掉标记后的标题/条目起始文字
    dot_depth: int = 0
    ordered: bool = False


@dataclass(frozen=True)
class _ClassifiedLine:
    line: Line
    box: Box
    text: str
    compact: str
    size: float
    bold: bool
    bold_ratio: float
    estimated: bool
    baseline: float
    center_x: float
    marker: _Marker
    label: str  # heading / list / body
    level: int  # 若 label==heading 的初始层级
    reasons: tuple[str, ...]
    confidence: float


@dataclass(frozen=True)
class _BlockDraft:
    lines: tuple[Line, ...]
    role: ParagraphRole
    level: int
    list_level: int
    ordered: bool
    marker_left: float
    reasons: tuple[str, ...]
    confidence: float


# ---------------------------------------------------------------------------
# 规范化与基础工具
# ---------------------------------------------------------------------------


def _norm_key(text: str) -> str:
    """目录/书签匹配的规范化键：去全部空白、统一全半角括号与连字符、去尾部点号并小写。"""

    t = re.sub(r"\s+", "", text or "")
    t = (
        t.replace("（", "(")
        .replace("）", ")")
        .replace("．", ".")
        .replace("—", "-")
        .replace("–", "-")
    )
    t = re.sub(r"[.…·]+$", "", t)
    return t.lower()


def compact_len(text: str) -> int:
    return len(re.sub(r"\s+", "", text))


def _strip_num_prefix_key(key: str) -> str:
    """在已去空白的规范化键上剥除章节编号前缀（用于书签与正文空格差异兜底匹配）。"""

    for pat in (
        r"^第[0-9一二三四五六七八九十百零]{1,8}[章节篇部]",
        r"^[一二三四五六七八九十]{1,3}、",
        r"^[（(][^)）]{1,6}[)）]",
        r"^(?:\d+[.．]){1,3}\d*[.．]?|\d+[、]",
        r"^[A-Z][.．]",
    ):
        m = re.match(pat, key, re.IGNORECASE)
        if m and m.end() < len(key):
            return key[m.end() :]
    return key


def _point_y(dest: Any) -> float | None:
    """从 PyMuPDF 书签 dest 字典里只读提取目标 y 坐标（兼容 Point 或序列）。"""

    if not isinstance(dest, Mapping):
        return None
    to = dest.get("to")
    if to is None:
        return None
    y = getattr(to, "y", None)
    if isinstance(y, (int, float)):
        return float(y)
    if isinstance(to, (tuple, list)) and len(to) >= 2 and isinstance(to[1], (int, float)):
        return float(to[1])
    return None


def outline_items_from_toc(raw_toc: Sequence[Sequence[Any]]) -> list[OutlineItem]:
    """把 PyMuPDF ``get_toc(simple=False)`` 的返回转成纯数据 ``OutlineItem`` 列表。"""

    items: list[OutlineItem] = []
    for row in raw_toc or ():
        if isinstance(row, OutlineItem):
            items.append(row)
            continue
        if not isinstance(row, Sequence) or len(row) < 3:
            continue
        try:
            lvl = int(row[0])
        except (TypeError, ValueError):
            continue
        title = str(row[1] or "").strip()
        try:
            page_1 = int(row[2])
        except (TypeError, ValueError):
            page_1 = -1
        dest = row[3] if len(row) >= 4 else None
        if not title:
            continue
        items.append(
            OutlineItem(
                level=max(1, min(6, lvl)),
                title=title,
                page_index=page_1 - 1 if page_1 >= 1 else -1,
                y=_point_y(dest),
            )
        )
    return items


# ---------------------------------------------------------------------------
# 目录页识别与条目解析
# ---------------------------------------------------------------------------


def _toc_dot_items(lines: Sequence[Line]) -> list[tuple[str, int, float, str, float]]:
    """返回 (title, page_num, x0, raw_text, y0) 列表（去重前）。"""

    raw: list[tuple[str, int, float, str, float]] = []
    for ln in lines:
        if ln.box is None or not ln.text:
            continue
        text = re.sub(r"\s+", " ", ln.text).strip()
        if not text or _RE_TOC_TITLE.match(text):
            continue
        m = _RE_DOT_LEADER.match(text)
        if not m:
            continue
        title = m.group("title").strip(" .…·\u3000")
        if len(_norm_key(title)) < 2 or title.isdigit():
            continue
        raw.append((title, int(m.group("num")), float(ln.box.x0), text, float(ln.box.y0)))
    return raw


_TOC_SLASH_NUM_RE = re.compile(r"^/\s*(\d{1,4})\s*$")
_TOC_TRAILING_NUM_RE = re.compile(r"^(.{2,90}?(?:[\u4e00-\u9fff）)】]))\s*(\d{1,3})\s*$")


def _toc_slash_items(lines: Sequence[Line]) -> list[tuple[str, int, float, str, float]]:
    """识别 `/ 页码` 独立行与左侧同行标题行配对的目录项（常见于文字层不带点线的书籍目录）。"""

    num_lines = [
        ln for ln in lines if ln.box is not None and _TOC_SLASH_NUM_RE.match(ln.text.strip())
    ]
    out: list[tuple[str, int, float, str, float]] = []
    for nl in num_lines:
        assert nl.box is not None
        nm = _TOC_SLASH_NUM_RE.match(nl.text.strip())
        assert nm is not None
        best: tuple[float, Line] | None = None
        for tl in lines:
            if tl is nl or tl.box is None or not tl.text.strip():
                continue
            t = tl.text.strip()
            if _TOC_SLASH_NUM_RE.match(t) or _RE_TOC_TITLE.match(t) or _RE_DOT_LEADER.match(t):
                continue
            dy = abs(tl.box.y0 - nl.box.y0)
            gap = nl.box.x0 - tl.box.x1
            if dy <= 3.0 and -2.0 <= gap <= 190.0:
                if best is None or dy < best[0]:
                    best = (dy, tl)
        if best is not None:
            tl = best[1]
            assert tl.box is not None
            out.append(
                (
                    tl.text.strip(),
                    int(nm.group(1)),
                    float(tl.box.x0),
                    tl.text.strip(),
                    float(tl.box.y0),
                )
            )
    return out


def _toc_trailing_num_lines(lines: Sequence[Line]) -> list[Line]:
    """识别目录条目页码直接贴在标题末尾（文字层丢点线）且右边缘对齐成组的行。"""

    cand: list[tuple[Line, float]] = []
    for ln in lines:
        if ln.box is None:
            continue
        t = re.sub(r"\s+", "", ln.text)
        if not t or _RE_DOT_LEADER.match(ln.text.strip()):
            continue
        m = _TOC_TRAILING_NUM_RE.match(ln.text.strip())
        if not m or len(t) < 8 or _RE_SENT_END.search(m.group(1)):
            continue
        mk = _parse_marker(ln.text)
        if mk.kind not in ("cn_paren", "cn_dunhao", "arabic_dotted", "zh_chapter"):
            continue
        cand.append((ln, float(ln.box.x1)))
    cand.sort(key=lambda item: item[1])
    out: list[Line] = []
    i = 0
    while i < len(cand):
        j = i + 1
        while j < len(cand) and cand[j][1] - cand[i][1] <= 2.0:
            j += 1
        if j - i >= 6:
            out.extend(ln for ln, _ in cand[i:j])
        i = j
    return out


def is_toc_page(lines: Sequence[Line], page_number: int) -> bool:
    """目录页判定：点线目录、斜杠页码列目录，或右侧等宽且页码贴尾的编号目录条目群。"""

    texts = [re.sub(r"\s+", " ", ln.text).strip() for ln in lines if ln.text and ln.text.strip()]
    dot_real = len(_toc_dot_items(lines))
    has_title = any(_RE_TOC_TITLE.match(t) for t in texts[:12])
    if (has_title and dot_real >= 3) or dot_real >= 5:
        return True
    slash_items = len(_toc_slash_items(lines))
    if (has_title and slash_items >= 4) or slash_items >= 6:
        return True
    return len(_toc_trailing_num_lines(lines)) >= 6


def _toc_row_paired_line_ids(lines: Sequence[Line]) -> set[int]:
    """页内小目录行识别：与右侧纵向对齐的独立页码数字同行（y 相差 ≤3pt）的文本行 id 集合。"""

    num_lines = [
        ln
        for ln in lines
        if ln.box is not None and re.fullmatch(r"\d{1,4}", ln.text.strip()) and ln.box.width <= 40.0
    ]
    num_lines.sort(key=lambda ln: float(ln.box.x1) if ln.box is not None else 0.0)
    flagged_nums: list[Line] = []
    i = 0
    while i < len(num_lines):
        j = i + 1
        b_i = num_lines[i].box
        while j < len(num_lines) and b_i is not None:
            b_j = num_lines[j].box
            if b_j is None or b_j.x1 - b_i.x1 > 2.5:
                break
            j += 1
        if j - i >= 3:
            flagged_nums.extend(num_lines[i:j])
        i = j
    out: set[int] = set()
    for nl in flagged_nums:
        assert nl.box is not None
        for tl in lines:
            if tl is nl or tl.box is None or not tl.text.strip():
                continue
            t = tl.text.strip()
            if _RE_TOC_TITLE.match(t) or _RE_DOT_LEADER.match(t):
                continue
            dy = abs(tl.box.y0 - nl.box.y0)
            gap = nl.box.x0 - tl.box.x1
            if dy <= 2.5 and -2.0 <= gap <= 180.0:
                out.add(id(tl))
    return out


def extract_toc_entries(lines: Sequence[Line], *, page_number: int) -> list[TocEntry]:
    """从目录页的 `Line` 序列提取目录条目。

    层级优先按明确编号深度（``1.1``→2、``1.1.1``→3 等），无明确点号深度时按左缩进 x0 离散档位推断。
    """

    del page_number
    raw = _toc_dot_items(lines) + _toc_slash_items(lines)
    dedup: dict[str, tuple[str, int, float, str, float]] = {}
    for item in raw:
        key = _norm_key(item[0]) + "#" + str(item[1])
        if key not in dedup or item[2] < dedup[key][2]:
            dedup[key] = item
    ordered = sorted(dedup.values(), key=lambda t: (round(t[4], 1), t[2]))
    xs = sorted({round(x[2], 1) for x in ordered})
    levels_x: list[float] = []
    for x in xs:
        if not levels_x or x - levels_x[-1] > 8.0:
            levels_x.append(x)

    out: list[TocEntry] = []
    for title, pnum, x0, text, _y in ordered:
        best_idx = 0
        best_d = abs(x0 - levels_x[0]) if levels_x else 0.0
        for idx, lx in enumerate(levels_x[1:], start=1):
            d = abs(x0 - lx)
            if d < best_d:
                best_idx, best_d = idx, d
        lvl = min(6, best_idx + 1)
        mk = _parse_marker(title)
        if mk.kind in ("zh_part", "arabic_space"):
            lvl = 1
        elif mk.kind == "zh_chapter":
            lvl = 1 if len(levels_x) <= 1 else min(lvl, 2)
        elif mk.kind == "arabic_dotted":
            lvl = min(6, max(1, mk.dot_depth))
        elif mk.kind == "arabic_dunhao":
            lvl = max(1, lvl)
        out.append(TocEntry(title=title, page_num=pnum, level=lvl, x0=x0, raw_text=text))
    return out


# ---------------------------------------------------------------------------
# 标记解析与特殊文本判断
# ---------------------------------------------------------------------------


def _parse_marker(text: str) -> _Marker:
    t = text.strip().translate(_FULLWIDTH_TRANS)
    m = _RE_REF_BRACKET.match(t)
    if m:
        return _Marker("ref_bracket", t[m.end() :])
    if t.count("□") + t.count("☐") >= 2:
        return _Marker("none", t)
    m = _RE_BULLET.match(t) or _RE_DASH_BULLET.match(t)
    if m:
        return _Marker("bullet", t[m.end() :], ordered=False)
    m = _RE_EMDASH_RUN.match(t)
    if m:
        return _Marker("dash", t[m.end() :], ordered=False)
    m = _RE_CIRCLED.match(t)
    if m:
        return _Marker("circled", t[m.end() :], ordered=True)
    for kind, pat in (
        ("zh_part", _RE_PART),
        ("zh_chapter", _RE_CHAPTER),
        ("zh_section", _RE_SECTION),
        ("cn_dunhao", _RE_CN_DUNHAO),
        ("cn_paren", _RE_CN_PAREN),
    ):
        m = pat.match(t)
        if m:
            return _Marker(kind, t[m.end() :], ordered=True)
    m = _RE_ALPHA_DOTTED.match(t)
    if m:
        label = t[m.end() :].strip()
        if label and _RE_HAS_WORD_CHAR.search(label) and not _RE_MATH_OR_RATIO_LABEL.match(label):
            return _Marker("alpha_dotted", label, dot_depth=m.group(1).count(".") + 1, ordered=True)
    m = _RE_ARABIC_DOTTED.match(t)
    if m:
        rest = t[m.end() :].strip()
        raw_num = re.sub(r"\s+", "", m.group(1)).replace("．", ".")
        if raw_num.startswith("0.") or raw_num.split(".")[-1] == "00":
            # 0.x 开头或 .00 结尾为格式化小数（0.75、1.00、31.00），不是章节多级编号
            return _Marker("none", t)
        if not rest or not _RE_HAS_WORD_CHAR.search(rest) or _RE_MATH_OR_RATIO_LABEL.match(rest):
            return _Marker("none", t)
        if "." in raw_num and _UNIT_AFTER_NUM_RE.match(rest.lstrip()):
            # 如“1.5 个百分点”“3.2 亿元”：小数接单位，归普通正文数字
            return _Marker("none", t)
        return _Marker("arabic_dotted", rest, dot_depth=raw_num.count(".") + 1, ordered=True)
    m3 = re.match(r"^(\d{1,2}(?:\.\d{1,2}){2})(?=[A-Z])(?=\S)", t)
    if m3:
        rest3 = t[m3.end() :].strip()
        if _RE_HAS_WORD_CHAR.search(rest3) and not _RE_MATH_OR_RATIO_LABEL.match(rest3):
            return _Marker("arabic_dotted", rest3, dot_depth=3, ordered=True)
    m = _RE_ARABIC_DOT1.match(t)
    if m and m.group(1) != "0":
        rest = t[m.end() :].strip()
        if rest and _RE_HAS_WORD_CHAR.search(rest) and not _RE_MATH_OR_RATIO_LABEL.match(rest):
            return _Marker("arabic_dotted", rest, dot_depth=1, ordered=True)
    m = _RE_ARABIC_DUNHAO.match(t)
    if m:
        return _Marker("arabic_dunhao", t[m.end() :], dot_depth=1, ordered=True)
    m = _RE_ARABIC_PAREN.match(t)
    if m:
        return _Marker("arabic_paren", t[m.end() :], dot_depth=1, ordered=True)
    m = _RE_ROMAN.match(t)
    if m:
        return _Marker("roman_num", t[m.end() :], dot_depth=1, ordered=True)
    m = _RE_ALPHA.match(t)
    if m:
        label = t[m.end() :]
        if _RE_AUTHOR_CONTINUATION.match(label):
            return _Marker("none", t)
        return _Marker("alpha_num", label, dot_depth=1, ordered=True)
    m = _RE_ARABIC_SPACE1.match(t)
    if m and not m.group(1).startswith(("19", "20")):
        rest = t[m.end() :].lstrip()
        if rest.startswith("月"):
            # “11 月1 日”等日期起始正文，裸数字属于月份而非列表编号
            return _Marker("none", t)
        # 无句点的裸数字编号（“1 引言”“3 方法”）仅对中文标题语境直接给编号标记；
        # 对英文正文断句行首（如“16 (Tables...”）不作列表编号依据，仅当后接大写英文单词时才保留候选
        if re.match(r"^[\u4e00-\u9fff]", rest):
            return _Marker("arabic_space", rest, dot_depth=1, ordered=True)
        if re.match(r"^[A-Z][^\W\d_]{2,}(?=\s|$)", rest):
            return _Marker("arabic_space", rest, dot_depth=1, ordered=False)
    return _Marker("none", t)


def _is_caption_like(text: str) -> bool:
    return bool(_RE_CAPTION_PREFIX.match(text))


def _is_special_heading(text: str, compact: str) -> bool:
    t = compact.lower().rstrip("—-:：").strip()
    if t.startswith(("关键词", "关键字", "keywords")):
        return len(compact) <= 12 and ":" not in t and "：" not in t
    return (
        t in _SPECIAL_HEADING_EXACT
        or bool(_SPECIAL_HEADING_PREFIX_RE.match(compact))
        or bool(_SPECIAL_HEADING_APPENDIX_RE.match(compact))
    )


def _is_big_font(size: float, body_size: float, estimated: bool) -> bool:
    if estimated:
        return size >= body_size * 1.22
    return size >= body_size * 1.15


def _is_medium_big_font(size: float, body_size: float, estimated: bool) -> bool:
    if estimated:
        return size >= body_size * 1.22
    return size >= body_size * 1.06


def _looks_like_list_sentence(
    text: str, size: float, body_size: float, bold: bool, full_ratio: float
) -> bool:
    """判断带编号的行是否更像句子型列表条目而非短标题。"""

    clen = compact_len(text)
    ends = bool(_RE_SENT_END.search(text))
    close_body = abs(size - body_size) <= max(0.9, body_size * 0.08)
    if ends and close_body and not bold:
        return True
    if close_body and not bold and clen > 34 and full_ratio >= 0.72:
        return True
    if clen > 46 and full_ratio >= 0.85 and not bold:
        return True
    cjk_n = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    if cjk_n >= 20 and full_ratio >= 0.78 and not bold and not _RE_COLON_END.search(text):
        return True
    return False


def _numbering_level_for_marker(
    mk: _Marker, *, has_chapter: bool, has_part: bool, has_roman_num: bool = False
) -> int:
    kind = mk.kind
    if kind == "zh_part":
        return 1
    if kind == "zh_chapter":
        return 2 if has_part else 1
    if kind == "zh_section":
        if has_part and has_chapter:
            return 3
        return 2 if has_chapter else 1
    if kind == "arabic_dotted":
        depth = max(1, mk.dot_depth)
        # dot_depth 已与节级一致（1 或 1. -> 1；1.1 -> 2；1.1.1 -> 3）。
        # 仅当文档在“章”之上还有“篇/部”（篇 L1、章 L2）时，阿拉伯编号整体顺延一级。
        return min(6, depth + (1 if (has_part and has_chapter) else 0))
    if kind == "cn_dunhao":
        return 2 if has_chapter else 1
    if kind == "cn_paren":
        return 3 if has_chapter else 2
    if kind == "arabic_paren":
        return 4 if has_chapter else 3
    if kind == "arabic_dunhao":
        return 3
    if kind == "arabic_space":
        return 1
    if kind == "roman_num":
        return 1
    if kind == "alpha_dotted":
        return max(2, min(6, mk.dot_depth))
    if kind == "alpha_num":
        # 有罗马数字一级（I./II.）时字母（A./B.）为二级；否则字母编号自身作为一级
        return 2 if has_roman_num else 1
    return 2


# ---------------------------------------------------------------------------
# 大纲与目录匹配
# ---------------------------------------------------------------------------


def _match_outline(
    text: str,
    y0: float,
    page_index: int,
    outline: Sequence[OutlineItem],
    page_height: float = 0.0,
    box_y1: float | None = None,
) -> OutlineItem | None:
    key = _norm_key(text)
    if len(key) < 2 or _RE_DOT_LEADER.match(text) or len(key) > 80:
        return None
    best: tuple[float, OutlineItem] | None = None
    for item in outline:
        if item.page_index != page_index:
            continue
        ikey = _norm_key(item.title)
        if len(ikey) < 2:
            continue
        exact = key == ikey
        contains = (
            len(ikey) >= 3
            and (ikey in key or key in ikey)
            and abs(len(key) - len(ikey)) <= max(6, len(ikey) * 0.25)
        )
        strip_eq = _strip_num_prefix_key(key) == _strip_num_prefix_key(ikey)
        if not (exact or contains or strip_eq):
            continue
        # PyMuPDF 对部分 LaTeX/named destination 返回的 dest.to.y 仍是 PDF 底向上坐标，
        # 对另一类目标则已转为顶向下坐标；此处对两种坐标系分别换算后取最近目标点。
        target_ys = [float(item.y)] if item.y is not None else []
        if item.y is not None and page_height > 0:
            target_ys.append(float(page_height) - float(item.y))
        if target_ys:
            ref_bottom = box_y1 if box_y1 is not None else y0
            dy = min(min(abs(y0 - ty), abs(ref_bottom - ty)) for ty in target_ys)
            max_dy = 48.0 if (exact or strip_eq) else 28.0
            if dy > max_dy:
                continue
        else:
            dy = 60.0
        score = (0.0 if exact else 20.0 if strip_eq else 40.0) + dy
        if best is None or score < best[0]:
            best = (score, item)
    return best[1] if best is not None else None


def _match_toc_entry(key_norm: str, context: StructureContext) -> TocEntry | None:
    if not context.toc_lookup or len(key_norm) < 2:
        return None
    ent = context.toc_lookup.get(key_norm)
    if ent is not None:
        return ent
    stripped = _strip_num_prefix_key(key_norm)
    if len(stripped) >= 3:
        for k, e in context.toc_lookup.items():
            if _strip_num_prefix_key(k) == stripped:
                return e
    return None


# ---------------------------------------------------------------------------
# 上下文构建
# ---------------------------------------------------------------------------


def _body_size_from_pages(pages: Sequence[Page]) -> float:
    weights: Counter[int] = Counter()
    for page in pages:
        for reg in page.regions:
            if reg.type is not RegionType.BODY:
                continue
            for ln in reg.lines:
                if ln.box is None:
                    continue
                visible = [ch for ch in ln.chars if not ch.text.isspace()]
                if len(visible) < 6:
                    continue
                sizes = [float(ch.size) for ch in visible if ch.size and ch.size > 0]
                if not sizes:
                    continue
                weights[round(float(median(sizes)) * 2)] += min(len(visible), 40)
    if not weights:
        all_sizes = [
            float(ch.size)
            for page in pages
            for reg in page.regions
            for ln in reg.lines
            for ch in ln.chars
            if not ch.text.isspace() and ch.size and ch.size > 0
        ]
        return float(median(all_sizes)) if all_sizes else 10.5
    top_bin = weights.most_common(1)[0][0]
    num = 0.0
    den = 0
    for b, w in weights.items():
        if abs(b - top_bin) <= 1:
            num += (b / 2.0) * w
            den += w
    return num / den if den else top_bin / 2.0


def _line_baseline(ln: Line, size: float) -> float:
    origins = [ch.origin[1] for ch in ln.chars if not ch.text.isspace()]
    if origins:
        return float(median(origins))
    return ln.box.y1 - 0.2 * size if ln.box else 0.0


def _extract_toc_from_pages(pages: Sequence[Page]) -> tuple[TocEntry, ...]:
    entries: list[TocEntry] = []
    for page in pages:
        all_lines = [ln for reg in page.regions for ln in reg.lines]
        if is_toc_page(all_lines, page.index + 1):
            entries.extend(extract_toc_entries(all_lines, page_number=page.index + 1))
    return tuple(entries)


def build_structure_context(
    pages: Sequence[Page],
    *,
    outline: Sequence[OutlineItem] = (),
    toc_entries: Sequence[TocEntry] | None = None,
) -> StructureContext:
    """两遍式统计文档正文字号、章节编号体系与已知层级标题的字号阶梯。"""

    body_size = _body_size_from_pages(pages)
    col_width = float(median([p.width for p in pages])) * 0.76 if pages else 450.0
    body_widths: list[float] = []
    body_x0s: list[float] = []
    for p in pages:
        for reg in p.regions:
            if reg.type is RegionType.BODY and reg.lines:
                ws = [
                    ln.box.width
                    for ln in reg.lines
                    if ln.box is not None and len(ln.text.strip()) >= 12
                ]
                xs = [ln.box.x0 for ln in reg.lines if ln.box is not None and ln.text.strip()]
                if ws:
                    body_widths.append(float(median(ws)))
                if xs:
                    body_x0s.append(float(Counter(round(x) for x in xs).most_common(1)[0][0]))
    if body_widths:
        col_width = max(100.0, float(median(body_widths)))
    body_left = (
        float(Counter(round(x / 5.0) * 5.0 for x in body_x0s).most_common(1)[0][0])
        if body_x0s
        else 50.0
    )

    has_chapter = False
    has_part = False
    has_cn_dunhao = False
    has_roman_num = False
    for p in pages:
        for reg in p.regions:
            if reg.type not in _TEXT_REGION_TYPES:
                continue
            for ln in reg.lines:
                t = ln.text.strip() if ln.text else ""
                if not t:
                    continue
                k = _parse_marker(t).kind
                has_chapter = has_chapter or k == "zh_chapter"
                has_part = has_part or k == "zh_part"
                has_cn_dunhao = has_cn_dunhao or k == "cn_dunhao"
                has_roman_num = has_roman_num or k == "roman_num"

    resolved_toc = tuple(toc_entries) if toc_entries is not None else _extract_toc_from_pages(pages)
    base_ctx = StructureContext(
        body_size=body_size,
        col_width=col_width,
        body_left=body_left,
        has_chapter=has_chapter,
        has_part=has_part,
        has_cn_dunhao=has_cn_dunhao,
        has_roman_num=has_roman_num,
        outline=tuple(outline),
        toc_entries=resolved_toc,
    )

    # 收集高置信层级标题的字号（编号规则直接给出 level，或与大纲/目录交叉验证）
    size_level_samples: list[tuple[float, int]] = []
    for p in pages:
        for reg in p.regions:
            if reg.type not in _TEXT_REGION_TYPES:
                continue
            for ln in reg.lines:
                if ln.box is None or not ln.text.strip():
                    continue
                text = ln.text.strip()
                if _RE_DOT_LEADER.match(text) or _is_caption_like(text) or compact_len(text) > 70:
                    continue
                vis = [ch for ch in ln.chars if not ch.text.isspace()]
                sizes = [float(ch.size) for ch in vis if ch.size and ch.size > 0]
                sz = float(median(sizes)) if sizes else float(ln.box.height)
                mk = _parse_marker(text)
                oi = _match_outline(text, ln.box.y0, p.index, base_ctx.outline, p.height, ln.box.y1)
                if oi is not None and not _RE_SENT_END.search(text):
                    size_level_samples.append((sz, oi.level))
                    continue
                if mk.kind in ("zh_part", "zh_chapter", "zh_section") and not _RE_SENT_END.search(
                    text
                ):
                    lvl = _numbering_level_for_marker(
                        mk, has_chapter=has_chapter, has_part=has_part
                    )
                    size_level_samples.append((sz, lvl))
                elif (
                    mk.kind == "arabic_dotted"
                    and mk.dot_depth >= 2
                    and not _RE_SENT_END.search(text)
                ):
                    lvl = _numbering_level_for_marker(
                        mk, has_chapter=has_chapter, has_part=has_part
                    )
                    size_level_samples.append((sz, lvl))

    by_lvl: dict[int, list[float]] = {}
    for sz, lvl in size_level_samples:
        by_lvl.setdefault(lvl, []).append(sz)
    ladder: list[tuple[float, int]] = []
    if by_lvl:
        for lvl in sorted(by_lvl):
            vals = by_lvl[lvl]
            med_v = float(median(vals))
            clean = [v for v in vals if v >= 0.88 * med_v] or vals
            ladder.append((float(median(clean)), lvl))
        ladder.sort(key=lambda x: (-x[0], x[1]))
        dedup: list[tuple[float, int]] = []
        for sz, lvl in ladder:
            if not dedup or abs(sz - dedup[-1][0]) > 0.4:
                dedup.append((sz, lvl))
        ladder = dedup
    else:
        ladder = [(round(body_size * 1.45, 1), 1), (round(body_size * 1.2, 1), 2)]

    # 跨页重复出现的页顶/页底短文本（页眉、页脚、书名/刊名 running header）：出现在 ≥2 个不同页面
    header_hits: dict[str, set[int]] = {}
    for pi, p in enumerate(pages):
        seen_on_page: set[str] = set()
        for reg in p.regions:
            for ln in reg.lines:
                if ln.box is None or not ln.text.strip():
                    continue
                in_top = ln.box.y0 <= min(88.0, p.height * 0.11)
                in_bot = ln.box.y1 >= max(p.height - 68.0, p.height * 0.92)
                if not (in_top or in_bot):
                    continue
                nk = _norm_key(ln.text)
                if 3 <= len(nk) <= 60 and nk not in seen_on_page:
                    seen_on_page.add(nk)
                    header_hits.setdefault(nk, set()).add(pi)
    running_texts = frozenset(k for k, ps in header_hits.items() if len(ps) >= 2)

    return replace(base_ctx, heading_sizes=tuple(ladder), running_texts=running_texts)


# ---------------------------------------------------------------------------
# 单行分类（唯一评分入口）
# ---------------------------------------------------------------------------


def _classify_single_line(
    ln: Line,
    *,
    page_index: int,
    page_height: float = 0.0,
    region_type: RegionType,
    region_left: float,
    col_width: float,
    context: StructureContext,
    force_body: bool = False,
    force_body_reason: str = "",
    multi_cell_row: bool = False,
) -> _ClassifiedLine:
    assert ln.box is not None
    box = ln.box
    text = ln.text.strip()
    vis = [ch for ch in ln.chars if not ch.text.isspace()]
    sizes = [float(ch.size) for ch in vis if ch.size and ch.size > 0]
    size = float(median(sizes)) if sizes else float(box.height)
    estimated = any(ch.size_is_estimated for ch in vis)
    fonts = [str(ch.font) for ch in vis if ch.font]
    bchars = sum(1 for f in fonts if _BOLD_FONT_RE.search(f))
    bold_ratio = bchars / len(fonts) if fonts else 0.0
    bold = bool(fonts) and bold_ratio >= 0.5
    non_bold_chars = len(vis) - bchars

    compact = re.sub(r"\s+", "", text)
    mk = _parse_marker(text)
    full_ratio = min(1.5, (box.x1 - region_left) / max(60.0, col_width))
    oi = _match_outline(text, box.y0, page_index, context.outline, page_height, box.y1)
    te = None if force_body else _match_toc_entry(_norm_key(text), context)

    if force_body:
        oi = None

    def _as_body(reason: str, conf: float = 0.85) -> _ClassifiedLine:
        return _ClassifiedLine(
            ln,
            box,
            text,
            compact,
            size,
            bold,
            bold_ratio,
            estimated,
            _line_baseline(ln, size),
            (box.x0 + box.x1) / 2.0,
            mk,
            "body",
            0,
            (reason,),
            conf,
        )

    if force_body and not (
        force_body_reason != "toc_page_line"
        and _RE_TOC_TITLE.match(re.sub(r"\s+", " ", text))
        and compact_len(text) <= 12
    ):
        return _as_body(force_body_reason or "forced_non_heading")
    if (
        oi is None
        and multi_cell_row
        and compact_len(text) <= 34
        and not _is_special_heading(text, compact)
        and mk.kind not in ("zh_part", "zh_chapter", "zh_section", "cn_dunhao")
    ):
        return _as_body("multi_cell_table_row", 0.88)
    if (
        oi is None
        and _norm_key(text) in context.running_texts
        and (box.y0 <= 96.0 or (page_height > 0 and box.y1 >= page_height - 78.0))
    ):
        return _as_body("running_header_footer", 0.92)

    if (
        force_body
        and force_body_reason != "toc_page_line"
        and _RE_TOC_TITLE.match(re.sub(r"\s+", " ", text))
    ):
        # 目录页本身的主“目录/Contents”大字号标题保留一级标题身份（页眉小字目录同名项除外）
        return _ClassifiedLine(
            ln,
            box,
            text,
            compact,
            size,
            bold,
            bold_ratio,
            estimated,
            _line_baseline(ln, size),
            (box.x0 + box.x1) / 2.0,
            mk,
            "heading",
            1,
            ("toc_title",),
            0.95,
        )

    o_lvl = oi.level if oi is not None else None
    t_lvl = te.level if te is not None else None

    reasons: list[str] = []
    if o_lvl is not None:
        reasons.append(f"outline:L{o_lvl}")
    if t_lvl is not None:
        reasons.append(f"toc_entry:L{t_lvl}")

    clen = compact_len(text)
    ends_sent = bool(_RE_SENT_END.search(text))
    ends_clause = bool(_RE_CLAUSE_END.search(text))
    ends_colon = bool(_RE_COLON_END.search(text))
    big = _is_big_font(size, context.body_size, estimated)
    medium_big = _is_medium_big_font(size, context.body_size, estimated)

    # 明确非标题非列表保护：目录点线、参考文献/专利方括号段号、图表题注前缀
    if _RE_DOT_LEADER.match(text):
        return _ClassifiedLine(
            ln,
            box,
            text,
            compact,
            size,
            bold,
            bold_ratio,
            estimated,
            _line_baseline(ln, size),
            (box.x0 + box.x1) / 2.0,
            mk,
            "body",
            0,
            ("toc_dot_leader",),
            0.85,
        )
    if mk.kind == "ref_bracket":
        return _ClassifiedLine(
            ln,
            box,
            text,
            compact,
            size,
            bold,
            bold_ratio,
            estimated,
            _line_baseline(ln, size),
            (box.x0 + box.x1) / 2.0,
            mk,
            "body",
            0,
            ("ref_or_patent_bracket",),
            0.85,
        )
    if _is_caption_like(text):
        return _ClassifiedLine(
            ln,
            box,
            text,
            compact,
            size,
            bold,
            bold_ratio,
            estimated,
            _line_baseline(ln, size),
            (box.x0 + box.x1) / 2.0,
            mk,
            "body",
            0,
            ("caption_prefix",),
            0.85,
        )

    if oi is None and mk.kind == "dash" and not ends_sent:
        # 副标题或导语式破折号引导（如“——某某工作回顾”）不以句末/分号收尾，不按列表项处理
        return _as_body("dash_lead_without_sentence_end")

    if oi is None and compact.lower() == "appendix":
        # 独立“Appendix”栏目标签位于具体字母编号附录标题之上，不单列标题
        return _as_body("standalone_appendix_label")

    if oi is None and (
        re.search(r"连续出版物号|邮发代号|主管.{0,12}主办|主办/出版", compact)
        or re.match(r"^第\d{3,5}期.*出版", compact)
    ):
        # 报纸刊期/国内统一刊号/邮发代号等出版元信息块不是标题
        return _as_body("imprint_or_issue_metadata")

    if oi is None and re.fullmatch(r"\S{2,12}(?:主管|主办|承办)", compact):
        return _as_body("imprint_role_fragment")

    if oi is None and re.match(r"^[■□◆●]?本报(?:记者|通讯员)", compact):
        # 报刊记者/通讯员署名行（■本报记者…）不是项目符号列表
        return _as_body("reporter_byline")

    if oi is None and mk.kind == "none" and re.match(r"^(?:and|or|but)\s+\S", text):
        # 句首小写并列连词起行的折行片段（如“and from 1.899% to ...”）不是独立标题
        return _as_body("lowercase_conjunction_fragment")

    if oi is None and clen <= 18 and mk.kind in ("none", "arabic_space"):
        if re.match(r"^(?:\d{4}年\d{1,2}月|\d{1,2}日星期)", compact) or re.fullmatch(
            r"\d+(?:\.\d+)?(?:亿元|亿人次|万人次|万人|万亿元|万元|%|％)", compact
        ):
            # 报刊日期栏或纯数值+单位数据贴片不是章节标题
            return _as_body("date_or_stat_callout_label")

    # 纯数字/百分比/单位单字母短数值（如图表标签 +25%、1.64B、0.4c、坐标刻度）及孤立子图标签 (a)
    alpha_letters = sum(1 for ch in text if ch.isascii() and ch.isalpha())
    has_digit = any(ch.isdigit() for ch in text)
    if oi is None and (
        (not re.search(r"[\u4e00-\u9fff]", text) and alpha_letters <= 2 and has_digit)
        or _RE_SUBFIG_TAG.match(compact)
    ):
        return _as_body("non_lexical_short_label", 0.86)

    run_in_bold = (
        mk.kind in ("none", "alpha_num")
        and fonts
        and bchars >= 2
        and bold_ratio < 0.62
        and non_bold_chars >= 12
        and full_ratio >= 0.65
    )

    # ---- 标题分与列表分 ----
    h_score = 0.0
    l_score = 0.0
    if mk.kind in ("bullet", "circled", "dash"):
        l_score += 5.0
        reasons.append(f"marker_{mk.kind}")

    if _is_special_heading(text, compact):
        h_score += 4.0
        reasons.append("special_keyword")

    if mk.kind == "zh_part":
        h_score += 5.0
    elif mk.kind == "zh_chapter":
        if (
            oi is None
            and not bold
            and box.y0 < 62.0
            and clen <= 36
            and size <= max(13.0, context.body_size * 1.35)
        ):
            reasons.append("running_chapter_header")
            h_score += 0.0
        else:
            h_score += 5.0 if (clen <= 40 or big or bold) else 2.0
    elif mk.kind == "zh_section":
        h_score += 4.0 if not ends_sent else 1.0
    elif mk.kind == "arabic_dotted" and mk.dot_depth >= 2:
        # 形如 1.2 / 1.2.3：排除以逗号/句点结尾的句子行与正文大号量值句
        strong = not ends_sent and not ends_clause and clen <= 70
        h_score += 4.5 if strong else 0.5
        if ends_clause and abs(size - context.body_size) <= 0.8 and not bold:
            h_score -= 2.5
            reasons.append("clause_ending_decimal_guard")
    elif mk.kind == "alpha_dotted":
        strong = not ends_sent and not ends_clause and clen <= 70
        h_score += 4.5 if strong else 0.5
        if _looks_like_list_sentence(text, size, context.body_size, bold, full_ratio):
            l_score += 4.5
    elif mk.kind == "roman_num":
        # 罗马数字编号（I./II./VI.）多为章节或条款标题（含 IEEE 正文号 small-caps 标题）
        listy = _looks_like_list_sentence(text, size, context.body_size, bold, full_ratio)
        if listy:
            l_score += 4.0
            h_score += 1.0
        else:
            h_score += 4.3 if not ends_sent and clen <= 60 else 1.2
    elif mk.kind == "alpha_num":
        listy = _looks_like_list_sentence(text, size, context.body_size, bold, full_ratio)
        if listy:
            l_score += 5.0
            reasons.append("numbered_sentence")
        else:
            h_score += 3.3 if not ends_colon else 1.0
    elif mk.kind in (
        "arabic_dotted",
        "arabic_space",
        "arabic_dunhao",
        "cn_dunhao",
        "cn_paren",
        "arabic_paren",
    ):
        # 中文顿号/括号编号（一、/（一））若不句末收尾更像小节标题，不按整行句子判列表
        list_sent = _looks_like_list_sentence(
            text, size, context.body_size, bold, full_ratio
        ) and not (mk.kind in ("cn_dunhao", "cn_paren") and not ends_sent)
        if list_sent:
            l_score += 5.0
            reasons.append("numbered_sentence")
        elif (
            mk.kind == "arabic_dotted"
            and mk.dot_depth == 1
            and "。" in mk.label
            and not bold
            and not big
        ):
            # 形如“17.术语名。定义……”的编号词条/释义列表项
            l_score += 5.0
            reasons.append("numbered_gloss_entry")
        elif mk.kind == "arabic_space":
            # 裸数字+空格无标点分隔（“1 引言”或卡片数字编号“6 标题…”）：弱列表证据，避免误吞整行卡片标题
            if full_ratio >= 0.80 and clen >= 20 and not ends_colon and not big and not bold:
                l_score += 2.0
                reasons.append("arabic_space_full_line")
            else:
                h_score += 1.2
        elif mk.kind in ("arabic_paren", "arabic_dunhao") and not bold and not big:
            # 显式短枚举标记（1、/（1））即使短句未带句号也优先视为列表子项
            l_score += 4.2
            h_score += 0.4
        else:
            h_score += 1.5
        if mk.kind in ("cn_dunhao", "cn_paren") and not ends_sent and clen <= 28:
            h_score += 2.0
        if mk.kind == "cn_dunhao" and bold and ends_colon and clen <= 24:
            h_score += 2.0
            reasons.append("bold_cn_dunhao_subheading")
        if (
            mk.kind == "arabic_dotted"
            and mk.dot_depth == 1
            and medium_big
            and not ends_sent
            and not ends_colon
            and not ends_clause
            and clen <= 24
        ):
            h_score += 1.2
            reasons.append("medium_big_arabic_dot1_subhead")

    if big:
        h_score += 2.2
        l_score -= 1.0
        reasons.append("size_big")
    elif medium_big:
        h_score += 1.0

    if bold and not run_in_bold:
        size_floor_ok = size >= context.body_size * 0.94
        if (
            clen <= 32
            and not ends_sent
            and not ends_colon
            and not ends_clause
            and (size_floor_ok or oi is not None)
        ):
            h_score += 3.2 if mk.kind == "none" else 1.8
            reasons.append("bold_short")
        elif clen <= 45 and not ends_colon and mk.kind not in ("bullet", "circled"):
            h_score += 0.8
        elif (
            clen <= 66
            and big
            and not ends_colon
            and o_lvl is None
            and context.heading_sizes
            and any(
                abs(size - ls) <= max(0.35, context.body_size * 0.04)
                for ls, _ in context.heading_sizes
            )
        ):
            h_score += 1.3
            reasons.append("ladder_matched_bold_big_title")

    nonspace_chars = [ch for ch in ln.chars if not ch.text.isspace()]
    if (
        mk.kind == "none"
        and oi is None
        and len(nonspace_chars) >= 4
        and clen <= 32
        and not ends_sent
        and not ends_colon
        and sum(1 for ch in nonspace_chars if ch.font and "caps" in str(ch.font).lower())
        / len(nonspace_chars)
        >= 0.6
    ):
        h_score += 4.2
        reasons.append("small_caps_heading_font")

    # 字段标签型短句（如 Age group: Older adults，非独立章节标题）
    colon_pos = min(
        [p for p in (text.find(":"), text.find("：")) if p >= 0],
        default=-1,
    )
    if (
        colon_pos >= 0
        and 0 < colon_pos <= 22
        and not ends_colon
        and mk.kind == "none"
        and oi is None
        and not medium_big
        and len(re.sub(r"\s+", "", text[colon_pos + 1 :])) <= 13
    ):
        h_score -= 2.5
        reasons.append("inline_field_label")

    if (
        oi is None
        and mk.kind == "none"
        and size <= context.body_size * 1.12
        and re.search(r"[a-z]\d{1,2}(?:\s|$)", text)
    ):
        # 正文同号粗体短标签后紧跟脚注上标展平数字（如 Core contributors11），多为贡献分工标签而非章节标题
        h_score -= 3.5
        reasons.append("inline_footnote_marker_label")

    if (
        mk.kind == "none"
        and oi is None
        and medium_big
        and not bold
        and not ends_sent
        and not ends_colon
        and not ends_clause
        and clen <= 22
        and full_ratio <= 1.05
        and sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff") >= 6
        and sum(1 for ch in text if ch.isdigit()) <= 2
    ):
        h_score += 2.2
        reasons.append("medium_big_cjk_phrase_nonbold")

    if clen <= 28 and not ends_sent and not ends_clause and not ends_colon:
        h_score += 1.2
    if ends_clause and mk.kind == "none":
        h_score -= 2.5
    if ends_sent and mk.kind == "none":
        h_score -= 2.5
        if not bold and re.search(r"\d+\.\d+", text):
            h_score -= 2.0
            reasons.append("numeric_sentence_callout")
    if ends_colon and mk.kind not in ("zh_chapter", "zh_part"):
        colon_pen = 0.6 if (mk.kind == "cn_dunhao" and bold and clen <= 24) else 2.5
        h_score -= colon_pen
        l_score += 0.8
        reasons.append("colon_ending_lead")

    if (
        region_type is RegionType.TITLE
        and clen <= 60
        and not ends_sent
        and size >= context.body_size * 0.95
    ):
        h_score += 1.5

    if (
        oi is None
        and mk.kind == "none"
        and not (context.relaxed_sparse_title and big and size >= context.body_size * 1.6)
        and not any(c.islower() for c in text if c.isascii() and c.isalpha())
        and sum(1 for c in text if c.isascii() and c.isalpha()) >= 8
        and len([w for w in text.split() if any(c.isalpha() for c in w)]) >= 2
    ):
        h_score -= 3.0
        reasons.append("all_caps_banner_without_number")
    if (
        context.relaxed_sparse_title
        and big
        and oi is None
        and mk.kind == "none"
        and size >= context.body_size * 1.6
        and clen <= 28
        and not ends_sent
        and not ends_colon
        and not ends_clause
    ):
        # 稀疏短页的大字号主标题（字号 ≥ 正文 1.6 倍）：无编号/非粗体/全大写也按标题处理
        h_score += 1.2
        reasons.append("big_short_title")

    if o_lvl is not None:
        if ends_sent and clen > 40 and not big and not bold:
            h_score += 2.0
        else:
            h_score += 6.0
            l_score -= 3.0
    elif t_lvl is not None and not ends_sent and clen <= 70:
        h_score += 3.5
        l_score -= 2.0

    if run_in_bold:
        label = "body"
        reasons.append("run_in_bold_lead")
    elif mk.kind in ("bullet", "circled", "dash") and o_lvl is None:
        label = "list"
    elif h_score >= 4.2 and h_score >= l_score + 0.4:
        label = "heading"
    elif l_score >= 4.0 and (
        mk.kind in ("bullet", "circled")
        or (mk.kind in ("arabic_paren", "arabic_dunhao") and not bold and not big)
        or (mk.kind != "none" and not ends_sent and clen <= 70)
        or l_score >= 5.0
    ):
        label = "list"
    else:
        label = "body"

    if label == "heading":
        level = _heading_level_for(mk, o_lvl, t_lvl, size, bold, text, context)
        conf = 0.93 if o_lvl is not None else 0.86 if t_lvl is not None else 0.78
    else:
        level = 0
        conf = 0.85 if mk.kind in ("bullet", "dash") else 0.78
    reasons.append(f"h_score={h_score:.1f},l_score={l_score:.1f}")
    return _ClassifiedLine(
        ln,
        box,
        text,
        compact,
        size,
        bold,
        bold_ratio,
        estimated,
        _line_baseline(ln, size),
        (box.x0 + box.x1) / 2.0,
        mk,
        label,
        level,
        tuple(reasons),
        conf,
    )


def _heading_level_for(
    mk: _Marker,
    o_lvl: int | None,
    t_lvl: int | None,
    size: float,
    bold: bool,
    text: str,
    context: StructureContext,
) -> int:
    if o_lvl is not None:
        return max(1, min(6, o_lvl))
    if t_lvl is not None:
        return max(1, min(6, t_lvl))
    if mk.kind != "none":
        return max(
            1,
            min(
                6,
                _numbering_level_for_marker(
                    mk,
                    has_chapter=context.has_chapter,
                    has_part=context.has_part,
                    has_roman_num=context.has_roman_num,
                ),
            ),
        )
    if _is_special_heading(text, re.sub(r"\s+", "", text)):
        return 1
    if context.heading_sizes:
        nearest_size, nearest_lvl = min(context.heading_sizes, key=lambda it: abs(size - it[0]))
        if abs(size - nearest_size) <= max(1.0, context.body_size * 0.1):
            return max(1, min(6, nearest_lvl))
    ratio = size / max(1.0, context.body_size)
    if ratio >= 1.3:
        return 1
    if ratio >= 1.12:
        if context.heading_sizes and context.heading_sizes[0][0] / context.body_size < 1.2:
            return 1
        return 2
    return 2 if bold else 1


# ---------------------------------------------------------------------------
# 区域级分组与全页列表缩进聚类
# ---------------------------------------------------------------------------


def _can_merge_heading(prev: _ClassifiedLine, curr: _ClassifiedLine, body_size: float) -> bool:
    gap = curr.baseline - prev.baseline
    pitch = max(prev.size, curr.size) * 1.35
    if gap <= 0 or gap > pitch * 1.65:
        return False
    if abs(curr.size - prev.size) > max(1.0, prev.size * 0.08) or prev.bold != curr.bold:
        return False
    # 第二行不能自带编号/大纲/目录匹配，防止把相邻两个同级标题合并
    if curr.marker.kind != "none" or any(
        r.startswith(("outline:", "toc_entry:")) for r in curr.reasons
    ):
        return False
    if _RE_SENT_END.search(prev.text) and prev.marker.kind == "none" and compact_len(prev.text) > 6:
        return False
    if compact_len(prev.text + curr.text) > 70:
        return False
    # 水平重叠检查（防止跨栏或并列框误并）
    overlap_x = min(prev.box.x1, curr.box.x1) - max(prev.box.x0, curr.box.x0)
    if overlap_x <= 0:
        return False
    # 折行末行起点与前一行左端允许有悬挂缩进差（如“（一）”宽度和正文悬挂位差约 2 字符）
    left_close = abs(curr.box.x0 - prev.box.x0) <= max(16.0, body_size * 2.3)
    center_close = abs(curr.center_x - prev.center_x) <= max(8.0, body_size * 0.8)
    # 短末行（如 2~4 字标题尾词）中心可能明显偏左但起点接近悬挂位
    short_tail = compact_len(curr.text) <= 10 and abs(curr.box.x0 - prev.box.x0) <= max(
        24.0, body_size * 2.8
    )
    return left_close or center_close or short_tail


@dataclass(frozen=True)
class _StreamItem:
    line: Line
    region_type: RegionType
    reg_idx: int
    force_body: bool = False
    force_reason: str = ""
    multi_cell_row: bool = False


_RE_NUM_ONLY_LINE = re.compile(
    r"^(?:\d{1,2}(?:[.．]\d{1,2}){0,3}[.．]?|[A-Z][.．](?:\d{1,2}(?:[.．]\d{1,2})?)?|[A-Z]|[（(]\d{1,2}[)）])$"
)


def _merge_same_row_items(items: Sequence[_StreamItem], body_size: float) -> list[_StreamItem]:
    """合并同一基线上被拆成编号与标题文字两段的相邻碎片行（如 ``5.1`` + ``KChart Definitions``）。"""

    out: list[_StreamItem] = []
    for it in items:
        assert it.line.box is not None
        if out:
            prev = out[-1]
            assert prev.line.box is not None
            b1, b2 = prev.line.box, it.line.box
            gap = b2.x0 - b1.x1
            t1, t2 = prev.line.text.strip(), it.line.text.strip()
            is_num_split = (
                abs(b1.y0 - b2.y0) <= 2.0
                and -1.5 <= gap <= max(26.0, body_size * 2.2)
                and (
                    (_RE_NUM_ONLY_LINE.match(t1) and not _RE_NUM_ONLY_LINE.match(t2))
                    or (
                        _RE_NUM_ONLY_LINE.match(t2)
                        and not _RE_NUM_ONLY_LINE.match(t1)
                        and b2.x1 - b2.x0 < 60
                    )
                )
            )
            if is_num_split:
                chars1 = list(prev.line.chars)
                chars2 = list(it.line.chars)
                mid_chars: list[CharBox] = []
                if (
                    chars1
                    and chars2
                    and not chars1[-1].text.isspace()
                    and not chars2[0].text.isspace()
                ):
                    c0 = chars1[-1]
                    sp_w = max(1.0, min(gap, float(c0.size or body_size) * 0.5))
                    mid_chars.append(
                        CharBox(
                            text=" ",
                            box=Box(b1.x1, b1.y0, b1.x1 + sp_w, b1.y1),
                            origin=(b1.x1, c0.origin[1]),
                            source=c0.source,
                            font=c0.font,
                            size=c0.size,
                            color=c0.color,
                        )
                    )
                merged_chars = tuple(sorted(chars1 + mid_chars + chars2, key=lambda c: c.box.x0))
                out[-1] = _StreamItem(
                    line=Line(chars=merged_chars),
                    region_type=prev.region_type,
                    reg_idx=prev.reg_idx,
                    force_body=prev.force_body or it.force_body,
                    force_reason=prev.force_reason or it.force_reason,
                    multi_cell_row=prev.multi_cell_row and it.multi_cell_row,
                )
                continue
        out.append(it)
    return out


def _mini_toc_line_ids(page: Page, context: StructureContext) -> set[int]:
    """识别页内竖向堆叠的小目录/大纲侧栏（多行短文本同左缘、紧凑等距、无句末标点、窄于主栏宽）。"""

    lines = [
        ln
        for reg in page.regions
        if reg.type in _TEXT_REGION_TYPES
        for ln in reg.lines
        if ln.box is not None and ln.text.strip() and ln.box.y0 < page.height * 0.75
    ]
    long_widths = [ln.box.width for ln in lines if ln.box and compact_len(ln.text) >= 40]
    page_wide = float(median(long_widths)) if long_widths else context.col_width * 2.0
    narrow_limit = max(80.0, min(context.col_width, context.body_size * 13.0, page_wide * 0.5))
    groups: list[list[Line]] = []
    for ln in sorted(lines, key=lambda x: (round(x.box.x0 / 5.0), x.box.y0)):  # type: ignore[union-attr]
        if ln.box is None or ln.box.width > narrow_limit or compact_len(ln.text) > 30:
            continue
        if _parse_marker(ln.text.strip()).kind != "none":
            continue
        if not groups or abs(ln.box.x0 - groups[-1][0].box.x0) > 4.5:  # type: ignore[union-attr]
            groups.append([ln])
        else:
            groups[-1].append(ln)
    out: set[int] = set()
    for grp in groups:
        grp = sorted(grp, key=lambda x: x.box.y0)  # type: ignore[union-attr]
        run: list[Line] = []
        runs: list[list[Line]] = []
        for ln in grp:
            if run:
                prev = run[-1]
                pitch = ln.box.y0 - prev.box.y0  # type: ignore[union-attr]
                if pitch < max(5.0, context.body_size * 0.85) or pitch > max(
                    12.5, context.body_size * 1.45
                ):
                    if len(run) >= 4:
                        runs.append(run)
                    run = []
            run.append(ln)
        if len(run) >= 4:
            runs.append(run)
        for r in runs:
            non_end = sum(1 for x in r if not re.search(r"[。，,；;：:。！？]$", x.text.strip()))
            if non_end >= len(r) * 0.8:
                for x in r:
                    out.add(id(x))
    return out


def _alpha_option_line_ids(page: Page, context: StructureContext) -> set[int]:
    """识别整页对齐的选择题字母选项 A./B./C./D.（>=3 个不同字母、非粗体、非大字号、无大纲命中）。"""

    cands: list[Line] = []
    letters: set[str] = set()
    for reg in page.regions:
        if reg.type not in _TEXT_REGION_TYPES:
            continue
        for ln in reg.lines:
            if ln.box is None or not ln.text.strip():
                continue
            t = ln.text.strip().translate(_FULLWIDTH_TRANS)
            m = re.match(r"^([A-E])[.．]\s*(?=\S)", t)
            if not m:
                continue
            szs = [float(ch.size) for ch in ln.chars if not ch.text.isspace() and ch.size]
            sz = float(median(szs)) if szs else context.body_size
            vis = [ch for ch in ln.chars if not ch.text.isspace()]
            bolds = [1 for ch in vis if ch.font and _BOLD_FONT_RE.search(str(ch.font))]
            is_bold = bool(vis) and len(bolds) >= max(1, len(vis) // 2)
            if is_bold or sz > context.body_size * 1.12:
                continue
            if (
                _match_outline(
                    ln.text, ln.box.y0, page.index, context.outline, page.height, ln.box.y1
                )
                is not None
            ):
                continue
            letters.add(m.group(1))
            cands.append(ln)
    if len(letters) < 3:
        return set()
    xs = [ln.box.x0 for ln in cands if ln.box is not None]
    if xs and (max(xs) - min(xs) <= max(18.0, context.body_size * 2.0)):
        return {id(ln) for ln in cands}
    return set()


def _build_text_chains(page: Page, context: StructureContext) -> list[list[_StreamItem]]:
    """把相邻且纵向行距连续、水平对齐的文本区域行串成逻辑行链（消除 P1-04 跨区断裂）。"""

    all_lines = [ln for reg in page.regions for ln in reg.lines]
    toc_row_ids = _toc_row_paired_line_ids(all_lines)
    mini_toc_ids = _mini_toc_line_ids(page, context)
    alpha_opt_ids = _alpha_option_line_ids(page, context)
    page_is_toc = is_toc_page(all_lines, page.index + 1)
    title_reg_count = sum(
        1
        for reg in page.regions
        if reg.type is RegionType.TITLE and any(ln.text.strip() for ln in reg.lines)
    )
    title_dense_figure_page = False
    if title_reg_count >= 30:
        ol_hits = sum(
            1
            for reg in page.regions
            for ln in reg.lines
            if ln.box is not None
            and ln.text.strip()
            and _match_outline(
                ln.text, ln.box.y0, page.index, context.outline, page.height, ln.box.y1
            )
            is not None
        )
        title_dense_figure_page = ol_hits == 0
    text_lines = [
        ln
        for reg in page.regions
        if reg.type in _TEXT_REGION_TYPES
        for ln in reg.lines
        if ln.box is not None and ln.text.strip()
    ]
    text_lines_sorted = sorted(text_lines, key=lambda ln: ln.box.y0 if ln.box else 0.0)
    toc_main_id: int | None = None
    if page_is_toc:
        t_cands = [
            ln for ln in text_lines if _RE_TOC_TITLE.match(re.sub(r"\s+", " ", ln.text.strip()))
        ]
        if t_cands:

            def _t_sz(x: Line) -> float:
                vs = [float(c.size) for c in x.chars if not c.text.isspace() and c.size]
                return float(median(vs)) if vs else 0.0

            toc_main_id = id(max(t_cands, key=_t_sz))
    multi_cell_row_ids: set[int] = set()
    gi = 0
    while gi < len(text_lines_sorted):
        gj = gi + 1
        y_ref = text_lines_sorted[gi].box.y0  # type: ignore[union-attr]
        while (
            gj < len(text_lines_sorted) and abs(text_lines_sorted[gj].box.y0 - y_ref) <= 3.0  # type: ignore[union-attr]
        ):
            gj += 1
        row = text_lines_sorted[gi:gj]
        # 按水平位置分成互不重叠的离散文本块（同一列的碎片若水平重叠不重复计数）
        row_by_x = sorted(row, key=lambda ln: ln.box.x0 if ln.box else 0.0)
        clusters: list[Line] = []
        for ln in row_by_x:
            assert ln.box is not None
            if not clusters:
                clusters.append(ln)
            else:
                prev = clusters[-1]
                assert prev.box is not None
                if ln.box.x0 - prev.box.x1 > 8.0:
                    clusters.append(ln)
                elif ln.box.x1 > prev.box.x1:
                    # 同行轻微重叠/跨宽行，合并其横向跨度用首块近似
                    pass
        if len(clusters) >= 3:
            for ln in clusters:
                multi_cell_row_ids.add(id(ln))
        gi = gj

    chains: list[list[_StreamItem]] = []
    cur: list[_StreamItem] = []
    last_base: float | None = None

    def flush() -> None:
        nonlocal cur, last_base
        if cur:
            chains.append(cur)
            cur = []
        last_base = None

    for r_idx, reg in enumerate(page.regions):
        if reg.type not in _TEXT_REGION_TYPES:
            continue
        reg_lines = [ln for ln in reg.lines if ln.box is not None and ln.text.strip()]
        if not reg_lines:
            continue
        # 区域内按纵向位置稳定排序（同行保原序）
        reg_pairs = sorted(
            enumerate(reg_lines),
            key=lambda pair: (round(pair[1].box.y0 / 3.0), pair[0]),  # type: ignore[union-attr]
        )
        ordered_lns = [ln for _, ln in reg_pairs]
        for ln in ordered_lns:
            assert ln.box is not None
            sz_vals = [
                float(ch.size)
                for ch in ln.chars
                if not ch.text.isspace() and ch.size and ch.size > 0
            ]
            lsize = float(median(sz_vals)) if sz_vals else context.body_size
            baseline = _line_baseline(ln, lsize)
            dense_title_label = title_dense_figure_page and reg.type is RegionType.TITLE
            force_body = (
                page_is_toc
                or id(ln) in toc_row_ids
                or id(ln) in mini_toc_ids
                or id(ln) in alpha_opt_ids
                or dense_title_label
            )
            reason = (
                ("toc_main_title" if id(ln) == toc_main_id else "toc_page_line")
                if page_is_toc
                else (
                    "dense_title_figure_label"
                    if dense_title_label
                    else "toc_row_with_page_number"
                    if id(ln) in toc_row_ids
                    else (
                        "mini_toc_entry"
                        if id(ln) in mini_toc_ids
                        else ("choice_alpha_option" if id(ln) in alpha_opt_ids else "")
                    )
                )
            )
            item = _StreamItem(
                line=ln,
                region_type=reg.type,
                reg_idx=r_idx,
                force_body=force_body,
                force_reason=reason,
                multi_cell_row=id(ln) in multi_cell_row_ids,
            )
            if cur and last_base is not None:
                prev_ln = cur[-1].line
                assert prev_ln.box is not None
                dy_base = baseline - last_base
                b1, b2 = prev_ln.box, ln.box
                overlap_x = min(b1.x1, b2.x1) - max(b1.x0, b2.x0)
                same_row = abs(dy_base) <= lsize * 0.35 and abs(b1.y0 - b2.y0) <= 2.5
                next_line = 0.0 < dy_base <= lsize * 2.6 and (
                    overlap_x >= 0.3 * min(b1.width, b2.width) or abs(b2.x0 - b1.x0) <= lsize * 3.0
                )
                same_reg = r_idx == cur[-1].reg_idx
                if not same_reg and not (same_row or next_line):
                    flush()
                elif same_reg and not (same_row or next_line):
                    # 同一区域内正常换行也应连贯；若跳距过大则断开
                    if not (0.0 < dy_base <= lsize * 3.0 or same_row):
                        flush()
            elif cur:
                flush()
            cur.append(item)
            last_base = baseline
        # 不同区域之间只有满足行距/重叠条件才衔接（上面内层循环处理区域边界衔接）
    flush()
    return [_merge_same_row_items(ch, context.body_size) for ch in chains]


def _can_absorb_list_cont(
    item_last: _ClassifiedLine,
    curr: _ClassifiedLine,
    first_marker_x0: float,
    context: StructureContext,
    local_col_width: float,
) -> bool:
    if _RE_DOT_LEADER.match(curr.text) or _is_caption_like(curr.text):
        return False
    if curr.marker.kind not in ("none", "arabic_space"):
        return False
    offset = curr.box.x0 - first_marker_x0
    # 前一行已以中英文句末标点结束（。/！/？/;/./!）时，仅当下一行明显悬挂缩进对齐到条目文本列才继续吸收，
    # 否则视为下一段独立正文（防止英文 bullet 跨句号吞入后续正文段落）。
    if re.search(r"[。！？!?；;.]\s*$", item_last.text):
        if offset < max(8.0, context.body_size * 0.9):
            return False
    if _RE_COLON_END.search(curr.text):
        hanging_wrap = offset >= max(4.0, context.body_size * 0.4) and not re.search(
            r"[。！？!?；;.]\s*$", item_last.text
        )
        if not hanging_wrap:
            return False
    gap = curr.baseline - item_last.baseline
    pitch = max(context.body_size, item_last.size) * 1.45
    if gap <= 0 or gap > pitch * 1.45:
        return False
    if abs(curr.size - item_last.size) > max(1.5, item_last.size * 0.15):
        return False
    overlap_x = min(item_last.box.x1, curr.box.x1) - max(item_last.box.x0, curr.box.x0)
    if overlap_x <= 0:
        return False
    # 悬挂缩进续行：比项目符号左缘右缩 0.4~6.5 个字宽
    if max(4.0, context.body_size * 0.4) <= offset <= context.body_size * 6.5:
        return True
    # 通栏齐左续行（中文书常见“●”顶格、续行与正文左边界对齐且比符号左缘略偏左）：
    # 要求上一行接近通栏宽度（未在行中提前收短），避免短圆点后把下一段正文并入
    fullish = item_last.box.x1 >= first_marker_x0 + local_col_width * 0.62 and (
        item_last.box.width >= local_col_width * 0.45
    )
    return -context.body_size * 3.2 <= offset < max(4.0, context.body_size * 0.4) and fullish


def _drafts_for_items(
    items: Sequence[_StreamItem], *, page_index: int, page_height: float, context: StructureContext
) -> list[_BlockDraft]:
    non_empty = [it for it in items if it.line.box is not None and it.line.text.strip()]
    if not non_empty:
        return []
    boxes = [it.line.box for it in non_empty if it.line.box is not None]
    xs = [round(b.x0 / 4.0) * 4.0 for b in boxes]
    region_left = float(Counter(xs).most_common(1)[0][0]) if xs else context.body_left
    reg_widths = [
        it.line.box.width
        for it in non_empty
        if it.line.box is not None and len(it.line.text.strip()) >= 15
    ]
    col_width = max(
        context.col_width * 0.85, float(median(reg_widths)) if reg_widths else context.col_width
    )

    cl: list[_ClassifiedLine] = [
        _classify_single_line(
            it.line,
            page_index=page_index,
            page_height=page_height,
            region_type=it.region_type,
            region_left=region_left,
            col_width=col_width,
            context=context,
            force_body=it.force_body,
            force_body_reason=it.force_reason,
            multi_cell_row=it.multi_cell_row,
        )
        for it in non_empty
    ]
    labels = [c.label for c in cl]

    # 非粗体无编号的同字号短尾行紧贴前一行正文且宽度更窄：属折行尾行而非独立标题
    # （如多栏卡片标题第二行“时通报……”字号与第一行完全相同，而真实小标题字号大于上下正文）
    for k in range(1, len(cl)):
        if labels[k] == "heading" and labels[k - 1] == "body":
            cur_c, prev_c = cl[k], cl[k - 1]
            if (
                not cur_c.bold
                and cur_c.marker.kind == "none"
                and "size_big" not in cur_c.reasons
                and not any(r.startswith("outline:") for r in cur_c.reasons)
                and abs(cur_c.size - prev_c.size) <= 0.5
                and 0 < cur_c.baseline - prev_c.baseline <= max(cur_c.size, prev_c.size) * 1.85
                and prev_c.box.width >= cur_c.box.width
                and prev_c.box.x1 >= cur_c.box.x1 - 2.0
                and min(prev_c.box.x1, cur_c.box.x1) - max(prev_c.box.x0, cur_c.box.x0) > 0
            ):
                labels[k] = "body"

    # 标题末行被单独判成正文短尾词（如“重点”）：满足字号/行距/重叠条件时并入前标题
    promoted_tail_ids: set[int] = set()
    for k in range(1, len(cl)):
        if labels[k] == "body" and labels[k - 1] == "heading":
            prev_c, cur_c = cl[k - 1], cl[k]
            explicit_body_reasons = {
                "date_or_stat_callout_label",
                "imprint_or_issue_metadata",
                "imprint_role_fragment",
                "reporter_byline",
                "standalone_appendix_label",
                "dash_lead_without_sentence_end",
            }
            if (
                compact_len(cur_c.text) <= 12
                and not (len(cur_c.reasons) == 1 and cur_c.reasons[0] in explicit_body_reasons)
                and cur_c.marker.kind == "none"
                and not re.search(r"[。！？.!?]\s*$", prev_c.text)
                and abs(cur_c.size - prev_c.size) <= max(1.2, prev_c.size * 0.12)
                and 0 < cur_c.baseline - prev_c.baseline <= prev_c.size * 2.2
                and min(prev_c.box.x1, cur_c.box.x1) - max(prev_c.box.x0, cur_c.box.x0) > 0
                and abs(cur_c.box.x0 - prev_c.box.x0) <= max(28.0, context.body_size * 2.8)
            ):
                labels[k] = "heading"
                promoted_tail_ids.add(id(cur_c.line))

    drafts: list[_BlockDraft] = []
    i = 0
    n = len(cl)
    while i < n:
        lab = labels[i]
        if lab == "heading":
            j = i + 1
            while (
                j < n
                and labels[j] == "heading"
                and (
                    _can_merge_heading(cl[j - 1], cl[j], context.body_size)
                    or id(cl[j].line) in promoted_tail_ids
                )
            ):
                j += 1
            gf = cl[i:j]
            lead = next(
                (
                    g
                    for g in gf
                    if g.marker.kind != "none"
                    or any(r.startswith(("outline:", "toc_entry:")) for r in g.reasons)
                ),
                gf[0],
            )
            drafts.append(
                _BlockDraft(
                    lines=tuple(g.line for g in gf),
                    role=ParagraphRole.HEADING,
                    level=lead.level,
                    list_level=0,
                    ordered=False,
                    marker_left=gf[0].box.x0,
                    reasons=tuple(dict.fromkeys(r for g in gf for r in g.reasons[:2])),
                    confidence=max(g.confidence for g in gf),
                )
            )
            i = j
        elif lab == "list":
            j = i + 1
            last = cl[i]
            while j < n:
                if labels[j] != "body":
                    break
                if not _can_absorb_list_cont(last, cl[j], cl[i].box.x0, context, col_width):
                    break
                last = cl[j]
                j += 1
            gf = cl[i:j]
            ordered = gf[0].marker.kind != "bullet"
            drafts.append(
                _BlockDraft(
                    lines=tuple(g.line for g in gf),
                    role=ParagraphRole.LIST_ITEM,
                    level=0,
                    list_level=0,
                    ordered=ordered,
                    marker_left=gf[0].box.x0,
                    reasons=gf[0].reasons,
                    confidence=0.86 if gf[0].marker.kind == "bullet" else 0.78,
                )
            )
            i = j
        else:
            j = i + 1
            while j < n and labels[j] == "body":
                j += 1
            body_lines = [g.line for g in cl[i:j]]
            groups_idx = group_line_indices(body_lines, role=ParagraphRole.BODY)
            for gidx in groups_idx:
                glines = tuple(body_lines[k] for k in gidx)
                drafts.append(
                    _BlockDraft(
                        lines=glines,
                        role=ParagraphRole.BODY,
                        level=0,
                        list_level=0,
                        ordered=False,
                        marker_left=glines[0].box.x0 if glines[0].box else region_left,
                        reasons=("body_paragraph",),
                        confidence=0.8,
                    )
                )
            i = j
    return drafts


def _assign_list_levels_page(
    page: Page, drafts_by_region: dict[int, list[_BlockDraft]], body_size: float
) -> dict[int, list[int]]:
    """在全页范围内按栏左锚点分组、按标记左缘 x0 聚类，为列表项统一回填 list_level（0 起）。"""

    raw_lefts: list[float] = []
    for reg in page.regions:
        if reg.type in (RegionType.BODY, RegionType.LIST) and reg.lines:
            xs = [ln.box.x0 for ln in reg.lines if ln.box is not None and ln.text.strip()]
            if xs:
                raw_lefts.append(float(Counter(round(x) for x in xs).most_common(1)[0][0]))
    anchors: list[float] = []
    for x in sorted(raw_lefts):
        if not anchors or x - anchors[-1] > 18.0:
            anchors.append(x)

    out: dict[int, list[int]] = {r_idx: [0] * len(ds) for r_idx, ds in drafts_by_region.items()}
    by_anchor: dict[float, list[tuple[int, int, float]]] = {}
    for r_idx, drafts in drafts_by_region.items():
        for d_idx, d in enumerate(drafts):
            if d.role is not ParagraphRole.LIST_ITEM:
                continue
            x = d.marker_left
            cands = [a for a in anchors if a <= x + 8.0]
            anchor = max(cands) if cands else (anchors[0] if anchors else 0.0)
            by_anchor.setdefault(anchor, []).append((r_idx, d_idx, x))

    tol = max(7.0, body_size * 0.6)
    for items in by_anchor.values():
        xs = sorted({round(x, 1) for _, _, x in items})
        clusters: list[float] = []
        for x in xs:
            if not clusters or x - clusters[-1] > tol:
                clusters.append(x)
        # 若相邻簇仅差一个常见缩进步（如一级条目 2 字符缩进对齐，二级 4 字符缩进），保持按簇号排层级；
        # 对首簇本身深于栏左锚点超过 1.2 倍字号的情况，若全页仅此一个偏移簇仍视为 0 级（局部缩进列表）。
        for r_idx, d_idx, x in items:
            lv = 0
            for ci, cx in enumerate(clusters):
                if abs(x - cx) <= tol * 0.6:
                    lv = ci
                    break
                if x < cx:
                    lv = max(0, ci - 1)
                    break
            else:
                lv = max(0, len(clusters) - 1)
            out[r_idx][d_idx] = min(6, lv)
    return out


def classify_page_headings_lists(page: Page, *, context: StructureContext) -> Page:
    """对单页文字区域做标题/列表识别并返回新的 `Page`（原页与块不可变）。"""

    page_szs: list[float] = []
    for reg in page.regions:
        if reg.type not in _TEXT_REGION_TYPES:
            continue
        for ln in reg.lines:
            if compact_len(ln.text) >= 8:
                ch_szs = [
                    float(ch.size)
                    for ch in ln.chars
                    if not ch.text.isspace() and ch.size and ch.size > 0
                ]
                if ch_szs:
                    page_szs.append(float(median(ch_szs)))
    local_ctx = context
    if len(page_szs) >= 10 and abs(float(median(page_szs)) - context.body_size) > max(
        2.5, context.body_size * 0.22
    ):
        local_ctx = replace(context, body_size=float(median(page_szs)))
    if local_ctx.relaxed_sparse_title:
        page_text_line_count = sum(
            len(reg.lines) for reg in page.regions if reg.type in _TEXT_REGION_TYPES
        )
        if page_text_line_count > 20:
            local_ctx = replace(local_ctx, relaxed_sparse_title=False)

    chains = _build_text_chains(page, local_ctx)
    drafts_by_origin: dict[int, list[_BlockDraft]] = {}
    line_reg_idx: dict[int, int] = {}
    for chain in chains:
        drafts = _drafts_for_items(
            chain, page_index=page.index, page_height=page.height, context=local_ctx
        )
        for d in drafts:
            first_ln = d.lines[0]
            origin = 0
            for it in chain:
                if it.line is first_ln:
                    origin = it.reg_idx
                    break
            drafts_by_origin.setdefault(origin, []).append(d)
            for ln in d.lines:
                line_reg_idx[id(ln)] = origin

    # 全页列表缩进层级回填
    flat_drafts: list[_BlockDraft] = []
    flat_origins: list[int] = []
    for reg_idx in sorted(drafts_by_origin):
        for d in drafts_by_origin[reg_idx]:
            flat_drafts.append(d)
            flat_origins.append(reg_idx)
    levels = _assign_list_levels_page(page, {0: flat_drafts}, local_ctx.body_size)[0]

    draft_level_map = {id(d): levels[i] for i, d in enumerate(flat_drafts)}
    # 无编号且未匹配大纲/目录的子标题：默认承接最近显式上级标题的下一级（同级连续无编号标题继承同级）
    draft_h_level: dict[int, int] = {}
    last_explicit_level: int | None = None
    last_unnum: tuple[float, int] | None = None
    last_h1_level: int | None = None
    ordered_h_drafts = sorted(
        [d for d in flat_drafts if d.role is ParagraphRole.HEADING and d.lines],
        key=lambda d: (
            round(d.lines[0].box.y0 if d.lines[0].box else 0.0, 1),
            d.lines[0].box.x0 if d.lines[0].box else 0.0,
        ),
    )
    for d in ordered_h_drafts:
        assert d.lines[0].box is not None
        if d.level == 1:
            last_h1_level = 1
        d0 = d.lines[0]
        szs = [
            float(ch.size) for ch in d0.chars if not ch.text.isspace() and ch.size and ch.size > 0
        ]
        dsize = float(median(szs)) if szs else context.body_size
        mk0 = _parse_marker(d0.text)
        if mk0.kind == "cn_dunhao" and _RE_COLON_END.search(d0.text) and last_h1_level is not None:
            lvl_cn = max(d.level, min(6, last_h1_level + 1))
            draft_h_level[id(d)] = lvl_cn
            last_unnum = None
            if lvl_cn == 1:
                last_explicit_level = lvl_cn
            continue
        has_ref = any(r.startswith(("outline:", "toc_entry:")) for r in d.reasons)
        explicit = (
            has_ref
            or mk0.kind != "none"
            or _is_special_heading(d0.text, re.sub(r"\s+", "", d0.text))
        )
        if explicit:
            last_explicit_level = d.level
            last_unnum = None
        else:
            if last_unnum is not None and abs(dsize - last_unnum[0]) <= 1.2:
                new_lvl = last_unnum[1]
            elif last_explicit_level is not None and last_explicit_level + 1 > d.level:
                new_lvl = min(6, last_explicit_level + 1)
            else:
                new_lvl = d.level
            draft_h_level[id(d)] = new_lvl
            last_unnum = (dsize, new_lvl)
    page_text_lines_for_tail = [
        (
            ln,
            float(
                median(
                    [float(ch.size) for ch in ln.chars if not ch.text.isspace() and ch.size]
                    or [local_ctx.body_size]
                )
            ),
        )
        for reg in page.regions
        if reg.type in _TEXT_REGION_TYPES
        for ln in reg.lines
        if ln.box is not None and ln.text.strip()
    ]
    wrap_tail_body_ids: set[int] = set()
    for d in flat_drafts:
        if d.role is not ParagraphRole.HEADING or not d.lines or d.lines[0].box is None:
            continue
        c0 = d.lines[0]
        if c0.box is None or _parse_marker(c0.text).kind != "none":
            continue
            continue
        if any(r.startswith(("outline:", "toc_entry:")) for r in d.reasons):
            continue
        cszs = [float(ch.size) for ch in c0.chars if not ch.text.isspace() and ch.size]
        csize = float(median(cszs)) if cszs else local_ctx.body_size
        if _is_big_font(csize, local_ctx.body_size, False):
            continue
        cvis = [ch for ch in c0.chars if not ch.text.isspace()]
        cbolds = [1 for ch in cvis if ch.font and _BOLD_FONT_RE.search(str(ch.font))]
        if cvis and len(cbolds) >= max(1, len(cvis) // 2):
            continue
        dset = {id(x) for x in d.lines}
        best_prev = None
        best_gap = None
        for pl, psz in page_text_lines_for_tail:
            if id(pl) in dset or pl.box is None:
                continue
            vgap = c0.box.y0 - pl.box.y1
            if vgap < -4.0 or vgap > max(3.5, local_ctx.body_size * 0.62):
                continue
            if abs(psz - csize) > 0.5:
                continue
            ox = min(pl.box.x1, c0.box.x1) - max(pl.box.x0, c0.box.x0)
            if ox < 5.0:
                continue
            if pl.box.x1 < c0.box.x1 - 2.0 or pl.box.width < c0.box.width:
                continue
            if re.search(r"[。！？.!?]\s*$", pl.text):
                continue
            if best_gap is None or vgap < best_gap:
                best_gap, best_prev = vgap, pl
        if best_prev is not None:
            wrap_tail_body_ids.add(id(d))

    new_regions: list[Region] = []
    for reg_idx, reg in enumerate(page.regions):
        if reg.type not in _TEXT_REGION_TYPES or not reg.lines:
            new_regions.append(reg)
            continue
        drafts = drafts_by_origin.get(reg_idx, [])
        for draft in drafts:
            out_role = ParagraphRole.BODY if id(draft) in wrap_tail_body_ids else draft.role
            level = draft_h_level.get(id(draft), draft.level)
            list_level = draft_level_map.get(id(draft), 0)
            para = lines_to_paragraph(
                draft.lines, page=page.index, role=out_role, body_left=context.body_left
            )
            para = replace(
                para,
                level=level if out_role is ParagraphRole.HEADING else 0,
                list_level=list_level if out_role is ParagraphRole.LIST_ITEM else 0,
            )
            if out_role is ParagraphRole.HEADING:
                reg_type = RegionType.TITLE
                type_reason = "p106_heading"
            elif out_role is ParagraphRole.LIST_ITEM:
                reg_type = RegionType.LIST
                type_reason = "p106_list_item"
            else:
                reg_type = RegionType.BODY
                type_reason = "p106_body"

            evidence = (
                reg.evidence
                if reg.evidence is Evidence.MODEL
                else (Evidence.BOTH if draft.confidence >= 0.85 else Evidence.RULE)
            )
            reasons = tuple(reg.reasons) + (type_reason,) + tuple(draft.reasons[:3])
            new_regions.append(
                Region(
                    type=reg_type,
                    box=para.provenance.box,
                    evidence=evidence,
                    confidence=draft.confidence,
                    block=para,
                    reasons=reasons,
                    lines=draft.lines,
                )
            )
    return replace(page, regions=tuple(new_regions))


def classify_document_headings_lists(
    model: DocumentModel,
    *,
    raw_toc: Sequence[Any] = (),
    toc_entries: Sequence[TocEntry] | None = None,
    relaxed_sparse_title: bool = False,
) -> DocumentModel:
    """在整篇文档范围建立标题字号阶梯与大纲/目录上下文后写入段落标题级别与列表层级。

    参数：
        model: 已做版面分析（如 ``build_document_layout``）的文档模型。
        raw_toc: PyMuPDF ``doc.get_toc(simple=False)`` 结果，或 ``OutlineItem`` 序列。
        toc_entries: 可选外部目录条目；缺省时自动识别文档内目录页行。
        relaxed_sparse_title: 启用稀疏短页大字号主标题守卫（语义模型渲染链路使用）。
    """

    outline_items: list[OutlineItem] = []
    for row in raw_toc or ():
        if isinstance(row, OutlineItem):
            outline_items.append(row)
        else:
            outline_items.extend(outline_items_from_toc([row]))
    context = build_structure_context(model.pages, outline=outline_items, toc_entries=toc_entries)
    if relaxed_sparse_title:
        context = replace(context, relaxed_sparse_title=True)
    new_pages = tuple(classify_page_headings_lists(p, context=context) for p in model.pages)
    return replace(model, pages=new_pages)


def _marker_is_ordered(text: str) -> bool:
    return _parse_marker(text).kind != "bullet"


def list_blocks_on_page(page: Page) -> tuple[ListBlock, ...]:
    """只读视图：把页面上相邻、同有序属性的列表项段落聚合为 ``ListBlock`` 元组。

    不修改 ``page.regions`` 与 ``Region.block``；不同 ``list_level`` 的连续嵌套子项保留在同一
    ``ListBlock.items`` 中（各 ``Paragraph.list_level`` 已记录自身层级）。
    """

    blocks: list[ListBlock] = []
    cur: list[Paragraph] = []
    cur_ordered: bool | None = None

    def flush() -> None:
        nonlocal cur, cur_ordered
        if not cur:
            return
        first = cur[0].provenance
        box = first.box
        for p in cur[1:]:
            box = box.union(p.provenance.box)
        prov = Provenance(
            page=page.index,
            box=box,
            source=first.source,
            evidence=first.evidence,
            confidence=first.confidence,
        )
        blocks.append(ListBlock(items=tuple(cur), provenance=prov, ordered=bool(cur_ordered)))
        cur = []
        cur_ordered = None

    for reg in page.regions:
        if reg.type is not RegionType.LIST:
            continue
        p = reg.block
        if not isinstance(p, Paragraph) or p.role is not ParagraphRole.LIST_ITEM:
            continue
        is_ordered = _marker_is_ordered(p.text)
        if cur and is_ordered != cur_ordered:
            flush()
        cur.append(p)
        cur_ordered = is_ordered
    flush()
    return tuple(blocks)
