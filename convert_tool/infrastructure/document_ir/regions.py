"""几何版面区域划分与类型判定（P1-04）。

把每一页划分成带类型的 `Region` 并按阅读顺序放进 `Page.regions`：

- 复用现有能力：框线提取 `form_layout_geometry._collect_rules`、PyMuPDF 表格检测
  `page.find_tables`、图片块（`dict` 中 `type==1`）、页面分类 `fidelity/profiler.py`、
  页眉页脚跨页归一比对 `fidelity/page_header.band_key`、公式特征
  `analysis/formula.looks_like_formula`、双栏思路推广到 N 栏的 `reading_order.order_boxes`。
- 文字行统一来自 P1-03 的 `CharBox`：文本层走 rawdict 逐字框，扫描件传入 `OcrPage` 时
  走 `chars_from_ocr_line`（OCR 行内顺序由阅读顺序排定后自然落到区域 `lines`）。
- 纯几何无法可靠判断的情况（例如文字与图片框大面积重叠、图像型手写墨迹位置明确但无模型
  佐证）标为 `UNDETERMINED`，交给 P3-01 版面模型处理；印章、公式、手写等不做逐样本正则硬凑。

本模块只生成 IR 数据，不修改任何现有 PDF→Word / OCR 转换链路。
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from typing import TYPE_CHECKING, Any

from convert_tool.domain.value_objects import OcrPage

from ..analysis.formula import looks_like_formula
from .chars import chars_from_ocr_line, chars_from_rawdict
from .model import Box, CharBox, DocumentModel, Evidence, Line, Page, PageKind, Region, RegionType
from .reading_order import max_columns_in_bands, order_boxes

if TYPE_CHECKING:
    from ..converters.source_cache import SourceTextCache

__all__ = [
    "build_document_layout",
    "extract_page_layout",
    "segment_page",
]

# 图注 / 表题前缀（与 fidelity/docx_figures.py 的图注口径一致，另补中文表题与英文表题）。
_CAPTION_PREFIX_RE = re.compile(
    r"^\s*(?:图\s*[0-9０-９一二三四五六七八九十]+|(?:fig(?:ure)?\.?)\s*\d+|"
    r"表\s*[0-9０-９一二三四五六七八九十]+|table\s*\d+)(?![0-9])",
    re.IGNORECASE,
)
_PAGE_NUMBER_RE = re.compile(
    r"^\s*(?:[-—–·.]\s*)?\d{1,4}(?:\s*[-—–·.])?\s*$|^\s*第\s*\d{1,4}\s*页(?:\s*(?:/|共)\s*\d{1,4}\s*页?)?\s*$"
)
_BULLET_RE = re.compile(r"^\s*(?:[•●○▪▫■□◆◇◦]|[-*]\s+)\S*")
# 字母编号列表（a) 或 (a)）右括号后必须跟空白再接非句读字符，避免把公式残片 “k),” “j).” 当列表。
_LIST_MARK_RE = re.compile(
    r"^\s*(?:\d{1,2}[)）]\s*|[（(]\d{1,2}[)）]\s*|[a-zA-Z][)）]\s+(?![.,;])|"
    r"[（(][a-zA-Z][)）]\s*|[①-⑳]|（[一二三四五六七八九十]{1,3}）)\s*\S+"
)
_TOC_DOTS_RE = re.compile(r"(?:\.{5,}|…{3,}|·{4,})\s*\d{1,4}\s*$")
_EQ_TAG_RE = re.compile(r"^\s*[（(]\s*\d{1,3}\s*[)）]\s*$")
_JOURNAL_HEADER_RE = re.compile(
    r"第\s*\d{1,4}\s*卷\s*第?\s*\d{1,4}\s*期|Vol\.?\s*\d+|No\.?\s*\d+|ISSN\s*\d{4}", re.IGNORECASE
)
_FIG_CAP_RE = re.compile(
    r"^\s*(?:图\s*[0-9０-９一二三四五六七八九十]+|fig(?:ure)?\.?\s*\d+)", re.IGNORECASE
)
_HAS_ALNUM_RE = re.compile(r"[0-9A-Za-z\u4e00-\u9fff]")
_CN_SECTION_RE = re.compile(
    r"^\s*(?:第[一二三四五六七八九十百千万\d]{1,10}[章节篇部]|[一二三四五六七八九十]{1,3}[、．.]|\d+\.\d{1,2}(?!\d)(?:\.\d{1,2}(?!\d)){0,2}\s*\S+)"
)
_CN_PAREN_ITEM_RE = re.compile(r"^\s*[（(][一二三四五六七八九十]{1,3}[)）]\s*\S+")
_NUM_SUBSECTION_RE = re.compile(r"^\s*\d{1,2}(?![.．、])\s*[\u4e00-\u9fff]")
_TOC_PIECE_NUM_RE = re.compile(
    r"^\s*(?:\d{1,2}(?:\.\d+){0,3}[.．]?|[一二三四五六七八九十]{1,3}[、])\s*"
)
_TOC_PAGE_NUM_RE = re.compile(r"^\s*\d{1,4}\s*$")
_DOTS_FRAG_RE = re.compile(r"(?:\.{4,}|…{2,}|·{3,})")
_BOLD_FONT_RE = re.compile(
    r"bold|black|heavy|semibold|medium|medi$|demi|simhei|黑体|微软雅黑|cmbx|cmssbx",
    re.IGNORECASE,
)
_MATH_FONT_RE = re.compile(
    r"math|cmmi|cmsy|cmex|symbol|cambria\s*math|lmmath|mtmi|mtsyn", re.IGNORECASE
)

# 印章红色像素阈值（与 ocr/enhance.py 的印刷红章判定口径一致）。
_SEAL_RED_LEVEL = 140
_SEAL_RED_DOMINANCE = 45


@dataclass(frozen=True)
class _TypedLine:
    line: Line
    box: Box
    text: str
    size: float
    bold: bool
    math_ratio: float

    @property
    def center_x(self) -> float:
        return (self.box.x0 + self.box.x1) / 2

    @property
    def center_y(self) -> float:
        return (self.box.y0 + self.box.y1) / 2


def _line_metrics(line: Line) -> _TypedLine | None:
    box = line.box
    text = line.text.strip()
    if box is None or not text or box.width <= 0 or box.height <= 0:
        return None
    visible = [ch for ch in line.chars if not ch.text.isspace()]
    sizes = [ch.size for ch in visible if ch.size and ch.size > 0]
    size = float(median(sizes)) if sizes else box.height
    bold_chars = sum(1 for ch in visible if ch.font and _BOLD_FONT_RE.search(ch.font))
    fonts_known = sum(1 for ch in visible if ch.font)
    bold = fonts_known > 0 and bold_chars >= len([ch for ch in visible if ch.font]) * 0.5
    math_chars = sum(1 for ch in visible if ch.font and _MATH_FONT_RE.search(ch.font))
    math_ratio = math_chars / len(visible) if visible else 0.0
    return _TypedLine(line=line, box=box, text=text, size=size, bold=bold, math_ratio=math_ratio)


def _intersection_area(a: Box, b: Box) -> float:
    w = max(0.0, min(a.x1, b.x1) - max(a.x0, b.x0))
    h = max(0.0, min(a.y1, b.y1) - max(a.y0, b.y0))
    return w * h


def _merge_boxes(boxes: Sequence[Box], *, gap_x: float = 2.0, gap_y: float = 2.0) -> list[Box]:
    """合并彼此重叠或极近的同类框（去重表格/图片碎片）。"""
    merged: list[Box] = []
    for box in sorted(boxes, key=lambda b: (round(b.y0, 1), round(b.x0, 1))):
        hit = None
        for index, current in enumerate(merged):
            gx = max(0.0, max(current.x0, box.x0) - min(current.x1, box.x1))
            gy = max(0.0, max(current.y0, box.y0) - min(current.y1, box.y1))
            if (
                gx <= gap_x
                and gy <= gap_y
                and (gx == 0 or gy == 0 or _intersection_area(current, box) > 0)
            ):
                hit = index
                break
            # 相交面积占较小框一半以上也合并。
            small = max(1.0, min(current.width * current.height, box.width * box.height))
            if _intersection_area(current, box) / small >= 0.5:
                hit = index
                break
        if hit is None:
            merged.append(box)
        else:
            merged[hit] = merged[hit].union(box)
    return merged


def _union_all(boxes: Sequence[Box]) -> Box | None:
    if not boxes:
        return None
    box = boxes[0]
    for item in boxes[1:]:
        box = box.union(item)
    return box


def _line_sort_key(item: _TypedLine) -> tuple[float, float]:
    return (round(item.box.y0, 1), item.box.x0)


def _body_font_size(lines: Sequence[_TypedLine]) -> float:
    """按字符数（上限 40）加权的中位字号作为正文字号估计，避免标题大字号拉高中位数。"""
    pairs = sorted((item.size, min(max(1, len(item.text)), 40)) for item in lines)
    total = sum(w for _, w in pairs)
    acc = 0
    for size, weight in pairs:
        acc += weight
        if acc >= total / 2:
            return size
    return 10.5


def _is_title_like(
    item: _TypedLine, body_size: float, page_width: float | None = None
) -> tuple[bool, str]:
    text = item.text
    compact_len = len(re.sub(r"\s+", "", text))
    if (
        compact_len == 0
        or compact_len > 80
        or not _HAS_ALNUM_RE.search(text)
        or text.endswith(("。", "；", ";"))
    ):
        return False, ""
    if item.size >= body_size * 1.25 and compact_len <= 60:
        return True, f"字号 {item.size:.1f}pt 明显大于正文 {body_size:.1f}pt"
    if item.size >= body_size * 1.12 and item.bold and compact_len <= 60:
        return True, f"粗体且字号 {item.size:.1f}pt 大于正文"
    if (
        _CN_SECTION_RE.match(text)
        and compact_len <= 45
        and (item.bold or item.size >= body_size * 1.05)
    ):
        # “第X章/节”“一、”“1.2 ” 等短标题样式；排除以逗号/分号收尾的长句。
        if not text.endswith(("，", ",", "：")):
            return True, "章节编号样式且篇幅短、字号/字重符合标题特征"
    if (
        _NUM_SUBSECTION_RE.match(text)
        and compact_len <= 26
        and (item.bold or item.size >= body_size * 1.06)
        and not text.endswith(("，", ",", "：", "。", "；", ";", "."))
    ):
        return True, "一级数字编号短标题（无空格或点号分隔，字重/字号符合）"
    if text.strip().lower() in ("abstract", "摘要", "abstract:"):
        return True, "独立 Abstract/摘要 小标题"
    letters = [ch for ch in text if ch.isalpha()]
    if (
        len(letters) >= 10
        and sum(ch.isupper() for ch in letters) / len(letters) >= 0.85
        and item.size >= body_size * 1.02
        and compact_len <= 70
        and not text.endswith((".", "。", ","))
    ):
        return True, "全大写短行且字号不小于正文（主标题/节标题常见样式）"
    if item.bold and compact_len <= 30 and text.startswith("第") and "章" in text[:8]:
        return True, "粗体短行且含章节标记"
    # 同字号粗体短居中标题（如名单页的分组小标题“AI 编译与计算架构”）；排除正文行内粗体引导短语。
    if (
        page_width is not None
        and item.bold
        and compact_len <= 22
        and item.size >= body_size * 0.95
        and not text.endswith((".", "，", ",", "。", "：", ":", "、"))
        and abs(item.center_x - page_width / 2) <= page_width * 0.16
    ):
        return True, "粗体短行且在页面中部水平居中（分组小标题样式）"
    return False, ""


_MATH_OP_SYMS = ("∑", "∫", "√", "±", "≤", "≥", "∈", "⊂", "⊃", "⊆", "⋐", "∪", "∩", "∂", "∇")


def _is_formula_line(item: _TypedLine) -> tuple[bool, str]:
    if len(item.text) > 140:
        return False, ""
    words = re.findall(r"[A-Za-z]{2,}", item.text)
    # 长英文句中嵌一个行内符号（如 an error of size δ/(1−σ) ...）属于正文句子，不作独立公式。
    if len(words) >= 5 and "=" not in item.text and item.math_ratio < 0.5:
        return False, ""
    if looks_like_formula(item.text):
        return True, "命中公式符号与结构规则 looks_like_formula"
    has_op = "=" in item.text or any(sym in item.text for sym in _MATH_OP_SYMS)
    if item.math_ratio >= 0.55 and has_op:
        return True, f"数学字体占比 {item.math_ratio:.0%} 且含运算符"
    if (
        has_op
        and item.math_ratio >= 0.25
        and len(words) <= 4
        and len(item.text) <= 60
        and not item.text.endswith("。")
    ):
        return True, f"含数学/关系运算符且数学字体占比 {item.math_ratio:.0%}、非长句"
    return False, ""


def _is_list_line(item: _TypedLine) -> tuple[bool, str]:
    if _BULLET_RE.match(item.text):
        return True, "以项目符号开头"
    if _TOC_DOTS_RE.search(item.text):
        return True, "含点线引导符与页码（目录项样式）"
    if _LIST_MARK_RE.match(item.text):
        # 带句末句号的短列表项（如 “1) 数据采集。”）仍算列表；长句首无编号样式则不算。
        if len(item.text) <= 90:
            return True, "以列表编号（1）/(a)/① 等）开头"
    return False, ""


def _is_caption_line(
    item: _TypedLine, figures: Sequence[Box], tables: Sequence[Box], body_size: float
) -> str | None:
    if (
        not _CAPTION_PREFIX_RE.match(item.text)
        or len(item.text) > 140
        or item.size > body_size * 1.35
    ):
        return None
    # 带冒号的短表题（如 'Table 1: Model architecture.'）即使对应无边框表未检出也归为表题。
    if (
        re.match(r"^\s*(?:table\s*\d+|表\s*\d+)\s*[:：]", item.text, re.IGNORECASE)
        and len(re.sub(r"\s+", "", item.text)) <= 60
    ):
        return "短表题前缀带冒号样式（兼容无边框表格题注）"
    for label, boxes, below_limit, above_limit in (
        ("图片", figures, 90.0, 60.0),
        ("表格", tables, 60.0, 60.0),
    ):
        for box in boxes:
            x_overlap = max(0.0, min(item.box.x1, box.x1) - max(item.box.x0, box.x0))
            near_x = x_overlap >= min(item.box.width, box.width) * 0.2 or (
                box.x0 - 10 <= item.center_x <= box.x1 + 10
            )
            if not near_x:
                continue
            below_gap = item.box.y0 - box.y1
            if -9.0 <= below_gap <= below_limit and item.center_y > box.y1 - 3.0:
                return f"匹配图/表编号前缀，位于{label}下方 {max(0.0, below_gap):.1f}pt 处"
            above_gap = box.y0 - item.box.y1
            if -9.0 <= above_gap <= above_limit and item.center_y < box.y0 + 3.0:
                return f"匹配图/表编号前缀，位于{label}上方 {max(0.0, above_gap):.1f}pt 处"
    return None


def _header_footer(
    item: _TypedLine, height: float, body_size: float, repeated: Mapping[str, str]
) -> tuple[RegionType, float, str] | None:
    from ..converters.fidelity.page_header import band_key

    key = band_key(item.text)
    is_number_like = not re.search(
        r"[A-Za-z\u4e00-\u9fff]", item.text.replace("第", "").replace("页", "")
    ) or bool(_PAGE_NUMBER_RE.match(item.text))
    if (
        item.center_y < height * 0.15
        and repeated.get(key) == "top"
        and len(key.replace("#", "")) >= 1
    ):
        return RegionType.HEADER, 0.92, "顶部首行文本跨页重复（归一化数字后命中 ≥60% 页）"
    if item.center_y > height * 0.85 and repeated.get(key) == "bottom":
        return RegionType.FOOTER, 0.92, "底部末行文本跨页重复（归一化数字后命中 ≥60% 页）"
    if _PAGE_NUMBER_RE.match(item.text) and is_number_like:
        if item.box.y0 > height * 0.85:
            return RegionType.FOOTER, 0.9, "底部页码样式独立行"
        if item.box.y1 < height * 0.08:
            return RegionType.HEADER, 0.78, "顶部页码样式独立行"
    if (
        item.center_y < height * 0.12
        and item.size <= body_size * 1.25
        and _JOURNAL_HEADER_RE.search(item.text)
    ):
        return RegionType.HEADER, 0.86, "顶部卷期号/ISSN 期刊眉题样式（页顶 12% 内）"
    # 极靠页面物理边缘的短行（不触及正文常见起始位置 70–100pt 区间）。
    if item.box.y1 <= height * 0.058 and item.size < body_size * 1.2 and len(item.text) <= 80:
        return RegionType.HEADER, 0.74, f"位于页顶 {item.box.y1:.1f}pt 边缘带内且非大字号标题"
    if item.box.y0 >= height * 0.935 and (
        item.size <= body_size * 1.08
        and len(item.text) <= 80
        and not item.text.rstrip().endswith("。")
        and not _CN_SECTION_RE.match(item.text)
    ):
        return RegionType.FOOTER, 0.74, f"位于页底 {item.box.y0:.1f}pt 边缘带内"
    # 页底脚注小字（字号明显小于正文、行宽非页码、位于页底 16% 区域，且非节标题/正文句首编号）。
    if (
        item.box.y0 >= height * 0.84
        and item.size <= body_size * 0.92
        and item.box.width >= 70
        and len(item.text.strip()) >= 8
        and not _CN_SECTION_RE.match(item.text)
        and not re.match(r"^\s*\d+\.\d+", item.text)
    ):
        return RegionType.FOOTER, 0.76, "页底脚注小字行（字号低于正文 8% 以上且位于底部 16% 区域）"
    return None


def _is_background_image(
    box: Box, page_w: float, page_h: float, metrics: Sequence[_TypedLine]
) -> bool:
    """判断图片框是否为页面衬底背景/底纹（而非内容插图）。"""
    area_ratio = (box.width * box.height) / max(1.0, page_w * page_h)
    if area_ratio >= 0.55 and box.width >= page_w * 0.75:
        return True
    # 框内压了大量宽正文行：说明文字是印在背景图之上的正文，不是图内标签。
    inside_long = sum(
        1
        for m in metrics
        if box.x0 <= m.center_x <= box.x1 and box.y0 <= m.center_y <= box.y1 and m.box.width >= 60
    )
    return inside_long >= 6 and area_ratio >= 0.3


def _merge_baseline_fragments(lines: Sequence[Line], table_boxes: Sequence[Box]) -> list[Line]:
    """把同一基线上横向紧邻的文字碎片拼成一条 `Line`（字符按 x 顺序排列）。

    同一行内换字体（粗体引导词、数学符号、上下标）常被 PDF 拆成多个 line。除小间距右接外，
    用“多行共享的左边缘列锚点”禁止跨表格列/跨栏拼接，同时避免把窄竖向 OCR 列框拼进横行。
    """
    protected: list[Line] = []
    free: list[Line] = []
    for ln in lines:
        b = ln.box
        if b is None or not ln.chars:
            continue
        cx, cy = (b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2
        tall_col = b.height > 4.5 * max(1.0, b.width) and b.height > 60.0
        if tall_col or any(t.x0 <= cx <= t.x1 and t.y0 <= cy <= t.y1 for t in table_boxes):
            protected.append(ln)
        else:
            free.append(ln)

    def _line_size(ln: Line) -> float:
        sizes = [c.size for c in ln.chars if c.size and c.size > 0]
        return median(sizes) if sizes else max(1.0, (ln.box.height if ln.box else 10.0))

    def _mathish(ln: Line) -> bool:
        if any(ch.font and _MATH_FONT_RE.search(ch.font) for ch in ln.chars):
            return True
        return any(sym in ln.text for sym in ("∑", "∫", "√", "∆", "±", "≤", "≥", "="))

    # 多行重复出现的左边界视为栏/列起点锚点，右向拼接跨过锚点时说明跨越了列边界，不拼。
    x0_bins: list[list[float]] = []
    for ln in sorted(free, key=lambda line: line.box.x0 if line.box else 0.0):
        if ln.box is None or ln.box.width < 10:
            continue
        x = ln.box.x0
        hit = next((g for g in x0_bins if abs(g[0] - x) <= 3.0), None)
        if hit is None:
            x0_bins.append([x])
        else:
            hit.append(x)
    anchors = sorted(sum(g) / len(g) for g in x0_bins if len(g) >= 4)

    def _crosses_anchor(left_x1: float, right_x0: float) -> bool:
        # 右碎片自身的左边界若就是一个重复列起点锚点（如双栏右栏 x0、表格第二列 x0），
        # 说明跨过了栏间空白进入新列，不能拼。因此把右端锚点一并纳入检查。
        lo, hi = min(left_x1, right_x0), max(left_x1, right_x0)
        return any(lo + 1.0 < a <= hi + 2.0 for a in anchors)

    merged: list[Line] = []
    for ln in sorted(
        free,
        key=lambda item: (
            (item.box.y0 + item.box.y1) / 2 if item.box else 0.0,
            item.box.x0 if item.box else 0.0,
        ),
    ):
        target_idx: int | None = None
        best_gap = float("inf")
        for idx, m in enumerate(merged):
            mb = m.box
            lb = ln.box
            if mb is None or lb is None:
                continue
            v_overlap = min(mb.y1, lb.y1) - max(mb.y0, lb.y0)
            min_h = max(1.0, min(mb.height, lb.height))
            compact_m = re.sub(r"\s+", "", m.text)
            compact_l = re.sub(r"\s+", "", ln.text)
            tiny_fragment = len(compact_l) <= 2 or len(compact_m) <= 2
            v_need = 0.32 if tiny_fragment else 0.5
            if v_overlap < min_h * v_need:
                # 下标/上标可完全落在基线框下方或上方：仅允许极短碎片在竖直错位很小且横向紧邻时并入。
                v_gap = max(lb.y0 - mb.y1, mb.y0 - lb.y1)
                base_sz_tmp = min(_line_size(m), _line_size(ln))
                gap_x_tmp = lb.x0 - mb.x1
                if not (
                    tiny_fragment
                    and v_gap <= max(4.5, base_sz_tmp * 0.45)
                    and -8.0 <= gap_x_tmp <= 16.0
                ):
                    continue
            gap_x = lb.x0 - mb.x1
            ms = _line_size(m)
            ls = _line_size(ln)
            base_size = min(ms, ls)
            if max(ms, ls) / max(1.0, base_size) > 2.2:
                continue
            # 普通字体切换碎片允许跨词间空格；数学行/同字号大标题/极短上下标碎片再放宽。
            limit = min(13.0, max(8.0, base_size * 1.05))
            if _mathish(m) or _mathish(ln):
                limit = max(limit, min(22.0, base_size * 1.7))
            if abs(ms - ls) <= 1.2 and ms >= 11.5:
                # 大号标题字号碎片之间常隔着 1em 空白（如 '3' 与 'Model' 间距 16.2pt）。
                limit = max(limit, min(24.0, ms * 1.65))
            if re.fullmatch(r"\s*\d+(?:\.\d+){0,3}[.．]?\s*", m.text or ""):
                limit = max(limit, 15.0)
            if len(compact_m) <= 2 or len(compact_l) <= 2:
                limit = max(limit, 16.0)
            left_tol = max(min(lb.width, 18.0), 12.0) if tiny_fragment else 2.0
            if not tiny_fragment and gap_x > 2.0 and _crosses_anchor(mb.x1, lb.x0):
                continue
            if -left_tol <= gap_x <= limit and abs(gap_x) < best_gap:
                target_idx = idx
                best_gap = abs(gap_x)
        if target_idx is None:
            merged.append(ln)
        else:
            prev = merged[target_idx]
            merged_chars = tuple(
                sorted((*prev.chars, *ln.chars), key=lambda c: (round(c.origin[0], 1), c.origin[1]))
            )
            merged[target_idx] = Line(chars=merged_chars)
    merged.extend(protected)
    return merged


def _is_tall_vertical_line(m: _TypedLine) -> bool:
    """竖向细长条（页侧旋转水印 `dir=(0,-1)` 或 OCR 把整列数字框成一条竖框）。"""
    return m.box.height > 4.5 * max(1.0, m.box.width) and m.box.height > 60.0


def _consolidate_figures_by_caption(
    figures: Sequence[Box], metrics: Sequence[_TypedLine], body_size: float
) -> list[Box]:
    """同一图号图注上方的多面板/多簇矢量或位图图形簇合并为一个图区域。"""
    caps = [
        m
        for m in metrics
        if _FIG_CAP_RE.match(m.text)
        and len(m.text) <= 220
        and m.size <= body_size * 1.3
        and m.box.height < 45
    ]
    result = list(figures)
    for cap in caps:
        # 固定本轮候选快照：合并按原下标计算，但删除/追加在整轮结束后统一重建，
        # 避免多组顺序 pop 导致后续组下标漂移（越界或误删不相干图框）。
        snapshot = list(result)
        cand_idx = []
        for idx, f in enumerate(snapshot):
            above_gap = cap.box.y0 - f.y1
            if not (-12.0 <= above_gap <= 95.0):
                continue
            x_ov = max(0.0, min(f.x1, cap.box.x1) - max(f.x0, cap.box.x0))
            if x_ov >= min(f.width, cap.box.width) * 0.15 or (
                f.x0 - 50 <= cap.center_x <= f.x1 + 50
            ):
                cand_idx.append(idx)
        if len(cand_idx) < 2:
            continue
        # 按底部 y 接近或簇间纵向间距 <=45pt 连成组（避免把相隔很远的上下两个独立图并在一起）。
        cand_idx.sort(key=lambda i: snapshot[i].y0)
        groups: list[list[int]] = [[cand_idx[0]]]
        for i in cand_idx[1:]:
            last_box = snapshot[groups[-1][-1]]
            cur_box = snapshot[i]
            gx = max(0.0, max(last_box.x0, cur_box.x0) - min(last_box.x1, cur_box.x1))
            gy = max(0.0, cur_box.y0 - max(snapshot[j].y1 for j in groups[-1]))
            if gy <= 45.0 and gx <= 70.0:
                groups[-1].append(i)
            else:
                groups.append([i])
        removed_ids: set[int] = set()
        added_boxes: list[Box] = []
        for g in groups:
            if len(g) < 2:
                continue
            ubox = _union_all([snapshot[i] for i in g])
            assert ubox is not None
            # 仅当合并组整体仍位于该图注上方合理距离内才合并。
            if cap.box.y0 - ubox.y1 > 95.0:
                continue
            for i in g:
                removed_ids.add(id(snapshot[i]))
            added_boxes.append(ubox)
        if removed_ids:
            result = [b for b in snapshot if id(b) not in removed_ids] + added_boxes
    return sorted(result, key=lambda b: (round(b.y0, 1), b.x0))


def _build_caption_regions(
    metrics: Sequence[_TypedLine],
    assigned: set[int],
    overlap_keys: set[tuple[float, float, float, float]],
    figures: Sequence[Box],
    tables: Sequence[Box],
    body_size: float,
    height: float,
    width: float,
    repeated: Mapping[str, str],
) -> tuple[list[Region], set[int]]:
    """识别图/表题起始行，并向下吸收同左边界、正常行距的题注续行，生成完整多行题注区域。"""
    tall = [_is_tall_vertical_line(m) for m in metrics]
    seed_reasons: dict[int, str] = {}
    for idx, item in enumerate(metrics):
        if idx in assigned or tall[idx]:
            continue
        if (item.box.x0, item.box.y0, item.box.x1, item.box.y1) in overlap_keys:
            continue
        if _header_footer(item, height, body_size, repeated) is not None:
            continue
        why = _is_caption_line(item, figures, tables, body_size)
        if why is not None:
            seed_reasons[idx] = why

    seed_ids = set(seed_reasons)
    used = set(assigned)
    consumed: set[int] = set()
    out: list[Region] = []
    for seed_idx in sorted(seed_ids, key=lambda i: (metrics[i].box.y0, metrics[i].box.x0)):
        if seed_idx in used:
            continue
        chain = [seed_idx]
        used.add(seed_idx)
        cur = metrics[seed_idx]
        while True:
            best_j: int | None = None
            best_key: tuple[float, float] | None = None
            for j, m in enumerate(metrics):
                if j in used or j in seed_ids or tall[j]:
                    continue
                if (m.box.x0, m.box.y0, m.box.x1, m.box.y1) in overlap_keys:
                    continue
                if _header_footer(m, height, body_size, repeated) is not None:
                    continue
                gap_y = m.box.y0 - cur.box.y1
                if not (-2.5 <= gap_y <= max(7.0, m.size * 0.85)):
                    continue
                if m.size > body_size * 1.22 or len(m.text.strip()) < 3:
                    continue
                if (
                    _is_title_like(m, body_size, width)[0]
                    or _BULLET_RE.match(m.text)
                    or _TOC_DOTS_RE.search(m.text)
                ):
                    continue
                if _is_formula_line(m)[0] and len(m.text.strip()) < 32:
                    continue
                x_ov = max(0.0, min(m.box.x1, cur.box.x1) - max(m.box.x0, cur.box.x0))
                left_ok = abs(m.box.x0 - metrics[chain[0]].box.x0) <= max(11.0, m.size * 1.25)
                center_ok = (
                    abs(m.center_x - cur.center_x) <= 18.0 and m.box.width <= cur.box.width * 1.4
                )
                if not left_ok and not center_ok:
                    continue
                if x_ov < min(m.box.width, cur.box.width) * 0.3 and not center_ok:
                    continue
                key = (m.box.y0, m.box.x0)
                if best_key is None or key < best_key:
                    best_j = j
                    best_key = key
            if best_j is None:
                break
            chain.append(best_j)
            used.add(best_j)
            cur = metrics[best_j]
        items = [
            metrics[i] for i in sorted(chain, key=lambda i: (metrics[i].box.y0, metrics[i].box.x0))
        ]
        ubox = _union_all([m.box for m in items])
        assert ubox is not None
        reasons = [seed_reasons[seed_idx]]
        if len(items) > 1:
            reasons.append(f"向下合并 {len(items) - 1} 行同左边界连续题注，构成完整图注/表题块")
        out.append(
            Region(
                RegionType.CAPTION,
                ubox,
                Evidence.RULE,
                0.86,
                reasons=tuple(reasons),
                lines=tuple(m.line for m in items),
            )
        )
        consumed.update(chain)
    return out, consumed


def _region_text(region: Region) -> str:
    return "".join("".join(ch.text for ch in ln.chars) for ln in region.lines)


def _merge_region_pair(a: Region, b: Region, why: str) -> Region:
    lines = tuple(
        sorted(
            (*a.lines, *b.lines),
            key=lambda ln: (
                round(ln.box.y0, 1) if ln.box else 0.0,
                ln.box.x0 if ln.box else 0.0,
            ),
        )
    )
    return Region(
        type=a.type,
        box=a.box.union(b.box),
        evidence=Evidence.RULE,
        confidence=min(a.confidence, b.confidence),
        reasons=tuple(dict.fromkeys((*a.reasons, why))),
        lines=lines,
    )


def _postprocess_formulas(
    regions: Sequence[Region], body_size: float, width: float
) -> list[Region]:
    """合并同一公式的水平/垂直数学碎片，并把邻近下标残片与右侧 (N) 公式编号并入公式区域。"""
    items = list(regions)
    # 1) 公式-公式块合并（同行左右碎片或紧邻上下行公式）。
    while True:
        merged_pair: tuple[int, int] | None = None
        for i in range(len(items)):
            if items[i].type is not RegionType.FORMULA:
                continue
            a = items[i]
            acy = (a.box.y0 + a.box.y1) / 2
            for j in range(i + 1, len(items)):
                if items[j].type is not RegionType.FORMULA:
                    continue
                b = items[j]
                bcy = (b.box.y0 + b.box.y1) / 2
                h_gap = max(0.0, max(a.box.x0, b.box.x0) - min(a.box.x1, b.box.x1))
                x_ov = max(0.0, min(a.box.x1, b.box.x1) - max(a.box.x0, b.box.x0))
                min_w = max(1.0, min(a.box.width, b.box.width))
                v_gap = max(a.box.y0, b.box.y0) - min(a.box.y1, b.box.y1)
                min_h = max(1.0, min(a.box.height, b.box.height))
                y_ov = max(0.0, min(a.box.y1, b.box.y1) - max(a.box.y0, b.box.y0))
                aligned_y = y_ov >= min_h * 0.45 or abs(acy - bcy) <= max(10.0, body_size * 1.15)
                same_band = aligned_y and h_gap <= min(width * 0.45, 230.0)
                stacked = v_gap <= max(11.0, body_size * 1.25) and x_ov / min_w >= 0.3
                if same_band or stacked:
                    merged_pair = (i, j)
                    break
            if merged_pair is not None:
                break
        if merged_pair is None:
            break
        i, j = merged_pair
        merged_r = _merge_region_pair(items[i], items[j], "同一显示公式/多行公式的相邻碎片合并")
        items[i] = merged_r
        items.pop(j)

    # 2) 公式邻近的小残片（下标字母、逗号、短运算符等 ≤4 字符且宽度小）归入最近公式块。
    formula_idx = {i for i, r in enumerate(items) if r.type is RegionType.FORMULA}
    extra_lines: dict[int, list[Line]] = {i: [] for i in formula_idx}
    extra_boxes: dict[int, list[Box]] = {i: [] for i in formula_idx}
    dropped: set[int] = set()
    for j, r in enumerate(items):
        if r.type not in (RegionType.UNDETERMINED, RegionType.BODY):
            continue
        txt_compact = re.sub(r"\s+", "", _region_text(r))
        if (
            not txt_compact
            or len(txt_compact) > 26
            or r.box.width > 150
            or r.box.height > max(body_size * 2.6, 42.0)
            or txt_compact.endswith("。")
        ):
            continue
        long_words = re.findall(r"[A-Za-z]{3,}", txt_compact)
        if len(long_words) > 3 and len(txt_compact) > 5:
            continue
        # 除纯符号短碎片外，较宽的条件式碎片须带数学/数字特征或与公式同一行紧邻，避免吞正文短语。
        tiny_piece = len(txt_compact) <= 4
        best_i: int | None = None
        best_d = float("inf")
        for i in formula_idx:
            fb = items[i].box
            rcy = (r.box.y0 + r.box.y1) / 2
            fcy = (fb.y0 + fb.y1) / 2
            dy = abs(rcy - fcy)
            y_ov = max(0.0, min(r.box.y1, fb.y1) - max(r.box.y0, fb.y0))
            if (
                dy > max(14.0, min(fb.height, 60.0) * 0.5)
                and y_ov < min(r.box.height, fb.height) * 0.4
            ):
                continue
            h_gap = max(0.0, max(fb.x0, r.box.x0) - min(fb.x1, r.box.x1))
            max_h_gap = 60.0 if tiny_piece else 48.0
            has_math_hint = any(
                ch.isdigit() or ch in "=+-−*/<>≤≥∈⊂⋐()[]{},.λψαβγ" for ch in txt_compact
            )
            if not tiny_piece and not has_math_hint:
                continue
            if h_gap <= max_h_gap and dy + h_gap < best_d:
                best_i = i
                best_d = dy + h_gap
        if best_i is not None:
            dropped.add(j)
            extra_boxes[best_i].append(r.box)
            extra_lines[best_i].extend(r.lines)

    for i in formula_idx:
        if extra_boxes[i]:
            boxes = [items[i].box, *extra_boxes[i]]
            ubox = _union_all(boxes)
            assert ubox is not None
            lines = tuple(
                sorted(
                    [*items[i].lines, *extra_lines[i]],
                    key=lambda ln: (
                        round(ln.box.y0, 1) if ln.box else 0.0,
                        ln.box.x0 if ln.box else 0.0,
                    ),
                )
            )
            items[i] = Region(
                type=RegionType.FORMULA,
                box=ubox,
                evidence=Evidence.RULE,
                confidence=items[i].confidence,
                reasons=tuple(
                    dict.fromkeys(
                        (
                            *items[i].reasons,
                            f"吸收公式邻近 {len(extra_boxes[i])} 处上下标/符号短碎片",
                        )
                    )
                ),
                lines=lines,
            )
    return [r for idx, r in enumerate(items) if idx not in dropped]


def _borderless_kv_table_boxes(
    metrics: Sequence[_TypedLine],
    body_size: float,
    height: float,
    existing_tables: Sequence[Box],
    repeated: Mapping[str, str],
) -> list[Box]:
    """锚定在 Table N 题注上方的无边框参数表：≥4 行共享两列 x 簇且每格文字短促非句子。"""
    out: list[Box] = []
    caps = [
        m
        for m in metrics
        if re.match(r"^\s*(?:Table\s+\d+|表\s*[0-9０-９]+)\b|^\s*表\s*\d+[:：]?", m.text)
    ]
    for cap in caps:
        pool = [
            m
            for m in metrics
            if cap.box.y0 - 160.0 <= m.center_y < cap.box.y0 - 2.0
            and m.box.width <= 340.0
            and not _CAPTION_PREFIX_RE.match(m.text)
            and not tall_ok(m)
            and _header_footer(m, height, body_size, repeated) is None
            and not any(
                t.x0 <= m.center_x <= t.x1 and t.y0 <= m.center_y <= t.y1 for t in existing_tables
            )
        ]
        # 按视觉基线分组成表格行（同一行多个单元格各自是独立 Line）。
        rows: list[list[_TypedLine]] = []
        for m in sorted(pool, key=lambda x: (round(x.center_y, 1), x.box.x0)):
            if rows and abs(m.center_y - sum(i.center_y for i in rows[-1]) / len(rows[-1])) <= 4.5:
                rows[-1].append(m)
            else:
                rows.append([m])
        # 找连续的 4 行以上等距双列短文本段。
        for start in range(len(rows)):
            chain: list[list[_TypedLine]] = []
            for r in rows[start:]:
                r_sorted = sorted(r, key=lambda x: x.box.x0)
                compact_ok = all(len(i.text.strip()) <= 34 for i in r_sorted) and not any(
                    len(i.text.strip()) > 30 and i.text.rstrip().endswith("。") for i in r_sorted
                )
                two_cols = len(r_sorted) >= 2 and (r_sorted[1].box.x0 - r_sorted[0].box.x1) >= 6.0
                if not (compact_ok and two_cols):
                    break
                if chain:
                    prev_cy = sum(i.center_y for i in chain[-1]) / len(chain[-1])
                    cur_cy = sum(i.center_y for i in r_sorted) / len(r_sorted)
                    if not (3.0 <= cur_cy - prev_cy <= 26.0):
                        break
                    # 第一列 x0 与上一行第一列对齐。
                    if abs(r_sorted[0].box.x0 - min(i.box.x0 for i in chain[-1])) > 10.0:
                        break
                chain.append(r_sorted)
            if len(chain) < 4:
                continue
            items = [i for row in chain for i in row]
            ubox = _union_all([i.box for i in items])
            assert ubox is not None
            pad = Box(ubox.x0 - 6, ubox.y0 - 4, ubox.x1 + 6, ubox.y1 + 4)
            out.append(pad)
            break
    return out


def tall_ok(m: _TypedLine) -> bool:
    return not _is_tall_vertical_line(m)


def _assemble_toc_rows(
    lines: Sequence[Line], table_boxes: Sequence[Box], height: float, width: float
) -> tuple[list[Line], list[Box]]:
    """目录页的同一视觉行碎片（序号 + 标题 + 引导点 + 页码）先横向装配成完整目录行。

    仅在页面具有强目录特征时启用（≥3 行含引导点线，或 ≥8 行“左编号 + 右侧页码”结构），
    避免把普通正文/表格单元格跨行拼接。页眉页脚带（页顶 8% 与页底 14%）不参与装配。
    """
    pool: list[Line] = []
    for ln in lines:
        b = ln.box
        if b is None or not ln.chars or not ln.text.strip():
            continue
        cy = (b.y0 + b.y1) / 2
        if cy < height * 0.08 or cy > height * 0.86:
            continue
        if b.height > 4.5 * max(1.0, b.width) and b.height > 60.0:
            continue
        if any(t.x0 <= b.x0 + b.width / 2 <= t.x1 and t.y0 <= cy <= t.y1 for t in table_boxes):
            continue
        pool.append(ln)

    dot_count = sum(1 for ln in pool if _DOTS_FRAG_RE.search(ln.text))
    # 初步按视觉中心 y 分行。
    pool.sort(
        key=lambda ln: (
            (ln.box.y0 + ln.box.y1) / 2 if ln.box else 0.0,
            ln.box.x0 if ln.box else 0.0,
        )
    )
    rows: list[list[Line]] = []
    for ln in pool:
        b = ln.box
        assert b is not None
        cy = (b.y0 + b.y1) / 2
        placed = False
        for row in reversed(rows[-6:]):
            rbs = [x.box for x in row if x.box is not None]
            rcy = sum((rb.y0 + rb.y1) / 2 for rb in rbs) / len(rbs)
            if abs(cy - rcy) <= 4.5:
                row.append(ln)
                placed = True
                break
            if cy - rcy > 10.0:
                break
        if not placed:
            rows.append([ln])

    toc_like_rows = 0
    for row in rows:
        ordered = sorted(row, key=lambda x: x.box.x0 if x.box else 0.0)
        if len(ordered) < 2:
            continue
        left_txt = ordered[0].text.strip()
        right_txt = ordered[-1].text.strip()
        has_dots = any(_DOTS_FRAG_RE.search(x.text) for x in ordered)
        right_is_num = bool(_TOC_PAGE_NUM_RE.match(right_txt)) and bool(
            ordered[-1].box and ordered[-1].box.x0 > width * 0.45
        )
        left_is_num = bool(_TOC_PIECE_NUM_RE.match(left_txt)) or bool(
            _CN_PAREN_ITEM_RE.match(left_txt)
        )
        if has_dots or (left_is_num and right_is_num):
            toc_like_rows += 1

    if dot_count < 3 and toc_like_rows < 8:
        return list(lines), []

    assembled_ids: set[int] = set()
    out: list[Line] = []
    toc_boxes: list[Box] = []
    for row in rows:
        ordered = sorted(row, key=lambda x: x.box.x0 if x.box else 0.0)
        has_dots = any(_DOTS_FRAG_RE.search(x.text) for x in ordered)
        left_txt = ordered[0].text.strip() if ordered else ""
        right_txt = ordered[-1].text.strip() if ordered else ""
        right_is_num = bool(
            ordered
            and ordered[-1].box
            and _TOC_PAGE_NUM_RE.match(right_txt)
            and ordered[-1].box.x0 > width * 0.45
        )
        left_is_num = bool(_TOC_PIECE_NUM_RE.match(left_txt)) or bool(
            _CN_PAREN_ITEM_RE.match(left_txt)
        )
        gaps = [
            bx.x0 - ax.x1
            for i in range(len(ordered) - 1)
            if (ax := ordered[i].box) is not None and (bx := ordered[i + 1].box) is not None
        ]
        is_toc_row = len(ordered) >= 2 and (
            has_dots
            or (left_is_num and right_is_num)
            or (left_is_num and max(gaps, default=0.0) > 18.0 and toc_like_rows >= 8)
        )
        if is_toc_row:
            chars = [ch for ln in ordered for ch in ln.chars]
            chars.sort(key=lambda c: (round(c.origin[0], 1), c.origin[1]))
            merged = Line(chars=tuple(chars))
            out.append(merged)
            if merged.box is not None:
                toc_boxes.append(merged.box)
            for ln in ordered:
                assembled_ids.add(id(ln))
    for ln in lines:
        if id(ln) not in assembled_ids:
            out.append(ln)
    return out, toc_boxes


def _is_cn_paren_heading(
    item: _TypedLine,
    metrics: Sequence[_TypedLine],
    body_size: float,
    width: float,
    height: float,
    repeated: Mapping[str, str],
) -> bool:
    """正文内 “（一）短标题” 独占一行、下方紧跟正文段落时判为小节标题而非列表项。"""
    text = item.text.strip()
    compact_len = len(re.sub(r"\s+", "", text))
    if (
        not _CN_PAREN_ITEM_RE.match(text)
        or compact_len > 40
        or _TOC_DOTS_RE.search(text)
        or text.endswith(("。", "，", ",", "；", ";", "："))
        or not (body_size * 0.9 <= item.size <= body_size * 1.5)
    ):
        return False
    below: list[_TypedLine] = []
    for m in metrics:
        if m.box.y0 <= item.box.y1 - 3 or m.center_y <= item.center_y:
            continue
        if tall_ok(m) is False:
            continue
        if _header_footer(m, height, body_size, repeated) is not None:
            continue
        below.append(m)
    if not below:
        return False
    below.sort(key=lambda m: (m.box.y0, m.box.x0))
    nxt = below[0]
    gap = nxt.box.y0 - item.box.y1
    if not (0.0 <= gap <= max(22.0, body_size * 1.8)):
        return False
    if _CN_PAREN_ITEM_RE.match(nxt.text) and gap <= max(8.0, body_size * 1.0):
        # 紧邻下一个（二）编号项：属于密集列举项，不作标题。
        return False
    if nxt.box.width < width * 0.38:
        return False
    # 下一行像正文自然段（非目录点线、非居中短标题）。
    if _TOC_DOTS_RE.search(nxt.text) or _header_footer(nxt, height, body_size, repeated):
        return False
    return True


def _consolidate_figure_clusters(
    figures: Sequence[Box],
    metrics: Sequence[_TypedLine],
    body_size: float,
    repeated: Mapping[str, str],
    height: float,
) -> tuple[list[Box], list[list[_TypedLine]]]:
    """把同一图号下的邻近面板图簇合并为一个图框，并吸收面板间隙中的短标签文字。"""
    n = len(figures)
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union_set(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    caps = [m for m in metrics if _FIG_CAP_RE.match(m.text) and len(m.text) <= 220]
    for i in range(n):
        for j in range(i + 1, n):
            a, b = figures[i], figures[j]
            gx = max(0.0, max(a.x0, b.x0) - min(a.x1, b.x1))
            gy = max(0.0, max(a.y0, b.y0) - min(a.y1, b.y1))
            if gx > 85.0 or gy > 45.0:
                continue
            # 两图之间若有图号图注分隔，属于不同插图，不合并。
            top_edge = min(a.y1, b.y1)
            bot_edge = max(a.y0, b.y0)
            if any(top_edge - 6 <= (c.box.y0 + c.box.y1) / 2 <= bot_edge + 6 for c in caps):
                continue
            union_set(i, j)

    groups: dict[int, list[int]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(i)

    out_boxes: list[Box] = []
    out_extra: list[list[_TypedLine]] = []
    for idxs in groups.values():
        base = _union_all([figures[i] for i in idxs])
        assert base is not None
        members: list[_TypedLine] = []
        if len(idxs) > 1:
            # 吸收多面板合并包络内部及边缘 14pt 内的短图内标签（不吞图注或页眉页脚）。
            for m in metrics:
                if (
                    m.box.width > max(200.0, base.width * 0.7)
                    or len(re.sub(r"\s+", "", m.text)) > 45
                ):
                    continue
                if _CAPTION_PREFIX_RE.match(m.text) or _header_footer(
                    m, height, body_size, repeated
                ):
                    continue
                if m.box.height > 3.0 * m.box.width and m.box.height > 40:
                    continue
                cx, cy = m.center_x, m.center_y
                # 仅吸收面板包络内部或左右侧附近的标签；图下方图注行严禁并入。
                if base.x0 - 14 <= cx <= base.x1 + 14 and base.y0 - 4 <= cy <= base.y1 + 4:
                    members.append(m)
        ub = (
            _union_all(
                [
                    base,
                    *(
                        m.box
                        for m in members
                        if base.y0 - 4 <= m.box.y0 and m.box.y1 <= base.y1 + 6
                    ),
                ]
            )
            or base
        )
        out_boxes.append(ub)
        out_extra.append(members)
    order = sorted(
        range(len(out_boxes)), key=lambda i: (round(out_boxes[i].y0, 1), out_boxes[i].x0)
    )
    return [out_boxes[i] for i in order], [out_extra[i] for i in order]


def segment_page(
    *,
    index: int,
    width: float,
    height: float,
    lines: Sequence[Line],
    image_boxes: Sequence[Box] = (),
    vector_figure_boxes: Sequence[Box] = (),
    table_boxes: Sequence[Box] = (),
    seal_boxes: Sequence[Box] = (),
    repeated_bands: Mapping[str, str] | None = None,
    kind: PageKind | None = None,
    unlabeled_figure_boxes: Sequence[Box] = (),
    relaxed_columns: bool = False,
) -> Page:
    """纯几何 + 规则把一页的文字行与非文字框组装成带类型、按阅读顺序排列的 `Page`。

    参数中的 `lines` 使用 P1-03 的统一字符单元（文本层精确字符或 OCR 字符单元均可），
    因此本函数不依赖 PyMuPDF 对象，可用纯数据单测或离线审计直接调用。
    `vector_figure_boxes` 为矢量绘图密集簇外框；`unlabeled_figure_boxes` 用于几何证据不足
    的图形区域（标为 `UNDETERMINED`）。`relaxed_columns=True` 放宽稀疏双栏页面（短栏正文、
    宽栏沟、居中短标题）的栏沟/跨栏判定，仅供语义模型渲染链路使用，默认保持 P1-04 冻结口径。
    """
    repeated = repeated_bands or {}
    # 同一基线上因字体切换被 PDF 拆开的碎片（如页码 '第'/'7'/'页'、全大写标题分段）先按几何距离拼回逻辑行；
    # 落在表格框内的单元格文字行不拼，防止跨单元格串接。目录行先跨引导点装配成整行。
    raw_tables = _merge_boxes(table_boxes, gap_x=2.0, gap_y=2.0)
    lines, toc_row_boxes = _assemble_toc_rows(lines, raw_tables, height, width)
    lines = _merge_baseline_fragments(lines, raw_tables)
    # 放宽栏沟判定只针对真正的稀疏短页（文本行很少），避免影响常规多栏/密集正文页的既有排序
    relaxed_sparse = relaxed_columns and len(lines) <= 20
    metrics = [m for m in (_line_metrics(line) for line in lines) if m is not None]
    if not metrics and not (image_boxes or vector_figure_boxes or table_boxes or seal_boxes):
        return Page(index=index, width=width, height=height, regions=(), kind=kind, columns=1)
    body_size = (
        _body_font_size([m for m in metrics if not _is_tall_vertical_line(m)]) if metrics else 10.5
    )
    tall_flags = [_is_tall_vertical_line(m) for m in metrics]

    tables = _merge_boxes(table_boxes, gap_x=3.0, gap_y=3.0)
    tables = _merge_boxes(
        [
            *tables,
            *_borderless_kv_table_boxes(metrics, body_size, height, tables, repeated),
        ],
        gap_x=2.0,
        gap_y=2.0,
    )
    raw_figs = _merge_boxes(
        [b for b in image_boxes if b.width >= 12 and b.height >= 12],
        gap_x=4.0,
        gap_y=4.0,
    )
    # 衬底背景图与表格内嵌图片不单列顶层插图。
    raster_figs = [
        fig
        for fig in raw_figs
        if not _is_background_image(fig, width, height, metrics)
        and not any(_intersection_area(fig, tab) >= fig.width * fig.height * 0.6 for tab in tables)
    ]
    vector_figs = [
        vf
        for vf in vector_figure_boxes
        if vf.width >= 50
        and vf.height >= 30
        and vf.width * vf.height < width * height * 0.6
        and not any(_intersection_area(vf, tab) >= vf.width * vf.height * 0.6 for tab in tables)
        and sum(
            1
            for m in metrics
            if vf.x0 <= m.center_x <= vf.x1 and vf.y0 <= m.center_y <= vf.y1 and m.box.width >= 140
        )
        < 8
    ]
    seal_candidates = _merge_boxes(seal_boxes, gap_x=4.0, gap_y=4.0)
    # 发票监制章/电子章常以独立小位图嵌入：若位图尺寸与印章相当且被印章覆盖，则该位图本身就是印章而非插图照片。
    stamp_bitmaps = [
        fig
        for fig in raster_figs
        if any(
            fig.width * fig.height <= s.width * s.height * 2.5
            and _intersection_area(fig, s) >= fig.width * fig.height * 0.5
            for s in seal_candidates
        )
    ]
    photo_figs = [fig for fig in raster_figs if fig not in stamp_bitmaps]
    # 位图与矢量簇重叠过半或同属多面板图（横向重叠且纵向间距较小）时合并为一个图框，
    # 避免流程图面板（图标位图 + 矢量卡片/曲线）拆成多个碎区域。
    figures: list[Box] = []
    for cand in [*vector_figs, *photo_figs]:
        merged_cand = cand
        hit_indices: list[int] = []
        for idx, existing in enumerate(figures):
            inter = _intersection_area(existing, merged_cand)
            smaller = max(1.0, min(existing.width * existing.height, cand.width * cand.height))
            gx = max(0.0, max(existing.x0, merged_cand.x0) - min(existing.x1, merged_cand.x1))
            gy = max(0.0, max(existing.y0, merged_cand.y0) - min(existing.y1, merged_cand.y1))
            overlap_x = max(
                0.0, min(existing.x1, merged_cand.x1) - max(existing.x0, merged_cand.x0)
            )
            min_w = max(1.0, min(existing.width, merged_cand.width))
            same_panel_group = overlap_x / min_w >= 0.25 and gy <= 30.0 and gx <= 8.0
            if inter / smaller >= 0.3 or same_panel_group:
                merged_cand = existing.union(merged_cand)
                hit_indices.append(idx)
        for idx in reversed(hit_indices):
            figures.pop(idx)
        figures.append(merged_cand)
    # 合并后再次剔除与表格大面积重叠的候选。
    figures = [
        f
        for f in figures
        if not any(_intersection_area(f, tab) >= f.width * f.height * 0.6 for tab in tables)
    ]
    # 红章本身的矢量边/小位图可能被误聚成图框：印章优先，去掉与印章重叠的非大幅照片图框。
    figures = [
        f
        for f in figures
        if not any(
            _intersection_area(f, s) >= min(f.width * f.height, s.width * s.height) * 0.3
            and f.width * f.height <= s.width * s.height * 2.5
            for s in seal_candidates
        )
    ]
    figures = _consolidate_figures_by_caption(figures, metrics, body_size)
    # 相邻多面板图簇合并并吸收面板间短标签，避免同一插图被拆成多个图框或把图内文字吐给正文。
    pre_assigned: list[list[_TypedLine]] = []
    if figures:
        figures, pre_assigned = _consolidate_figure_clusters(
            figures, metrics, body_size, repeated, height
        )

    regions: list[Region] = []

    # 1) 表格区域：吸收中心落在表格框内的文字行。
    assigned: set[int] = set()
    for tab in tables:
        inside: list[tuple[int, _TypedLine]] = []
        for idx, item in enumerate(metrics):
            if item.center_x < tab.x0 - 1 or item.center_x > tab.x1 + 1:
                continue
            if tab.y0 - 1 <= item.center_y <= tab.y1 + 1:
                inside.append((idx, item))
        inside.sort(key=lambda pair: _line_sort_key(pair[1]))
        for idx, _ in inside:
            assigned.add(idx)
        confidence = 0.92 if len(inside) >= 3 else 0.8
        table_reasons = (
            f"表格检测框（PyMuPDF find_tables / 框线网格），含文字行 {len(inside)} 行",
        )
        regions.append(
            Region(
                type=RegionType.TABLE,
                box=tab,
                evidence=Evidence.RULE,
                confidence=confidence,
                reasons=table_reasons,
                lines=tuple(item.line for _, item in inside),
            )
        )

    # 2) 印章区域：叠加在正文之上，不吞掉下面正文文字行，保持文字归属完整。
    for seal in seal_candidates:
        if seal.width * seal.height >= width * height * 0.5:
            continue
        # 印章叠在正文/落款上；中心落在大位图照片内部的红团通常是照片内容或图例色块，不作印章。
        seal_cx, seal_cy = (seal.x0 + seal.x1) / 2, (seal.y0 + seal.y1) / 2
        if any(fig.x0 <= seal_cx <= fig.x1 and fig.y0 <= seal_cy <= fig.y1 for fig in photo_figs):
            continue
        regions.append(
            Region(
                type=RegionType.SEAL,
                box=seal,
                evidence=Evidence.RULE,
                confidence=0.82,
                reasons=("高饱和红章油墨像素团（近圆/椭圆、空心环结构、非实心logo或橙字）",),
            )
        )

    # 3) 图片区域：中心落在图框内的短行属于图内嵌标签（如流程图节点文字），归入图区域。
    fig_internal: dict[int, list[_TypedLine]] = {}
    partial_overlap: dict[int, list[_TypedLine]] = {}
    panel_label_re = re.compile(r"^\s*[（(][a-zA-Z1-9][)）]\s*\S+")
    expanded_figs: list[Box] = list(figures)
    for fidx, extra_items in enumerate(pre_assigned):
        kept: list[_TypedLine] = []
        for item in extra_items:
            # 只把真正落在面板合并包络内的标签预归入图，避免与表格/正文重复。
            if any(t.x0 <= item.center_x <= t.x1 and t.y0 <= item.center_y <= t.y1 for t in tables):
                continue
            kept.append(item)
            for idx_m, m0 in enumerate(metrics):
                if m0 is item and idx_m not in assigned:
                    assigned.add(idx_m)
                    break
        fig_internal[fidx] = kept
    for fidx in range(len(figures)):
        fig_internal.setdefault(fidx, [])
    for idx, item in enumerate(metrics):
        if idx in assigned or tall_flags[idx]:
            continue
        line_area = max(1.0, item.box.width * item.box.height)
        overlaps = [
            (_intersection_area(item.box, fig) / line_area, fidx)
            for fidx, fig in enumerate(figures)
            if _intersection_area(item.box, fig) > 0
        ]
        overlaps.sort(reverse=True)
        if overlaps:
            ratio, fidx = overlaps[0]
            fig = figures[fidx]
            # 图底边缘外/压边的图注首行不归入图内部（避免图注第一行被图吃掉、剩余行落入正文）。
            is_bottom_caption = bool(
                _CAPTION_PREFIX_RE.match(item.text) and item.center_y >= fig.y1 - 10.0
            )
            if (
                fig.x0 - 1 <= item.center_x <= fig.x1 + 1
                and fig.y0 - 1 <= item.center_y <= fig.y1 + 1
                and item.box.width <= fig.width * 1.1
                and not is_bottom_caption
            ):
                fig_internal[fidx].append(item)
                assigned.add(idx)
            elif ratio >= 0.5 and not is_bottom_caption:
                partial_overlap.setdefault(fidx, []).append(item)
            continue
        # 多面板图最上方 (a)/(1) 子图标签常在图形外框上方一小段距离处，归入同一图区域。
        for fidx, fig in enumerate(figures):
            above_gap = fig.y0 - item.box.y1
            if -2.0 <= above_gap <= 24.0 and panel_label_re.match(item.text):
                x_ov = max(0.0, min(item.box.x1, fig.x1) - max(item.box.x0, fig.x0))
                if x_ov >= min(item.box.width, fig.width) * 0.2 or item.box.width < fig.width:
                    fig_internal[fidx].append(item)
                    expanded_figs[fidx] = fig.union(item.box)
                    assigned.add(idx)
                    break
    figures = expanded_figs

    for fidx, fig in enumerate(figures):
        inner = sorted(fig_internal[fidx], key=_line_sort_key)
        # 表 N 题注正下方的整幅位图/矢量框实际是表格图片（如芯片参数表截图），类型归表格。
        above_table_cap = any(
            re.match(r"^\s*(?:表\s*\d+|table\s*\d+)", m.text, re.IGNORECASE)
            and not _FIG_CAP_RE.match(m.text)
            and -8.0 <= fig.y0 - m.box.y1 <= 30.0
            and abs(m.center_x - (fig.x0 + fig.x1) / 2) <= fig.width * 0.7
            for m in metrics
        )
        fig_region_type = RegionType.TABLE if above_table_cap else RegionType.FIGURE
        reasons = ["PDF 图像块或矢量绘图密集簇（bbox 尺寸 ≥12×12pt）"]
        if above_table_cap:
            reasons.append("图框正上方紧邻表号题注（表 N），判定为图片形式的表格")
        if inner:
            reasons.append(f"图框内含 {len(inner)} 行图内标签文字（归入图区域，不单列正文）")
        regions.append(
            Region(
                type=fig_region_type,
                box=fig,
                evidence=Evidence.RULE,
                confidence=0.9 if fig in photo_figs else 0.78,
                reasons=tuple(reasons),
                lines=tuple(item.line for item in inner),
            )
        )
    # 4) 剩余文字行逐行判定页眉页脚、图注、公式、标题、列表，再聚合相邻同类行。
    # 同一基线上的碎片已在 _merge_baseline_fragments 中合并（含章节号与标题同行分段）。
    overlap_items_by_fig: dict[int, list[_TypedLine]] = {
        k: list(v) for k, v in partial_overlap.items()
    }
    overlap_keys = {
        (it.box.x0, it.box.y0, it.box.x1, it.box.y1)
        for items in overlap_items_by_fig.values()
        for it in items
    }
    caption_regions, caption_consumed = _build_caption_regions(
        metrics, assigned, overlap_keys, figures, tables, body_size, height, width, repeated
    )
    single_regions: list[Region] = list(caption_regions)
    toc_regions: list[Region] = []

    def _is_toc_row_box(b: Box) -> bool:
        return any(
            abs(b.x0 - tb.x0) <= 2.0
            and abs(b.y0 - tb.y0) <= 2.0
            and abs(b.x1 - tb.x1) <= 2.0
            and abs(b.y1 - tb.y1) <= 2.0
            for tb in toc_row_boxes
        )

    # 未被表格吸收的竖向长条框（页侧旋转边注/水印或 OCR 竖列长框）：几何上不作正文/标题，标未定。
    for idx, item in enumerate(metrics):
        if tall_flags[idx] and idx not in assigned:
            single_regions.append(
                Region(
                    RegionType.UNDETERMINED,
                    item.box,
                    Evidence.RULE,
                    0.35,
                    reasons=("页侧竖向长条文本（旋转边注/水印或竖列堆叠框），不作水平正文行",),
                    lines=(item.line,),
                )
            )

    pending: list[_TypedLine] = []
    for idx, item in enumerate(metrics):
        if idx in assigned or tall_flags[idx] or idx in caption_consumed:
            continue
        if (item.box.x0, item.box.y0, item.box.x1, item.box.y1) in overlap_keys:
            continue

        hf = _header_footer(item, height, body_size, repeated)
        if hf is not None:
            hf_type, conf, why = hf
            single_regions.append(
                Region(hf_type, item.box, Evidence.RULE, conf, reasons=(why,), lines=(item.line,))
            )
            continue

        if _is_toc_row_box(item.box):
            toc_regions.append(
                Region(
                    RegionType.LIST,
                    item.box,
                    Evidence.RULE,
                    0.86,
                    reasons=("目录整行装配：序号、标题文字、引导点与行尾页码同属一视觉行",),
                    lines=(item.line,),
                )
            )
            continue

        caption_why = _is_caption_line(item, figures, tables, body_size)
        if caption_why is not None:
            single_regions.append(
                Region(
                    RegionType.CAPTION,
                    item.box,
                    Evidence.RULE,
                    0.85,
                    reasons=(caption_why,),
                    lines=(item.line,),
                )
            )
            continue

        # 独立公式编号行 “(1)/(2)/（1）”：同一水平带附近有公式行时归为公式（不混入正文或列表）。
        if _EQ_TAG_RE.match(item.text) and any(
            k != idx
            and not tall_flags[k]
            and k not in assigned
            and abs(m.center_y - item.center_y) <= max(10.0, body_size * 1.2)
            and _is_formula_line(m)[0]
            for k, m in enumerate(metrics)
        ):
            single_regions.append(
                Region(
                    RegionType.FORMULA,
                    item.box,
                    Evidence.RULE,
                    0.78,
                    reasons=("独立公式编号（N）且邻近水平带有公式行",),
                    lines=(item.line,),
                )
            )
            continue

        is_formula, formula_why = _is_formula_line(item)
        if is_formula:
            single_regions.append(
                Region(
                    RegionType.FORMULA,
                    item.box,
                    Evidence.RULE,
                    0.85,
                    reasons=(formula_why,),
                    lines=(item.line,),
                )
            )
            continue

        is_title, title_why = _is_title_like(item, body_size, width)
        if is_title:
            single_regions.append(
                Region(
                    RegionType.TITLE,
                    item.box,
                    Evidence.RULE,
                    0.82,
                    reasons=(title_why,),
                    lines=(item.line,),
                )
            )
            continue

        if _is_cn_paren_heading(item, metrics, body_size, width, height, repeated):
            single_regions.append(
                Region(
                    RegionType.TITLE,
                    item.box,
                    Evidence.RULE,
                    0.82,
                    reasons=("（X）小节短标题独占一行、下方紧接自然段且非密集列举项",),
                    lines=(item.line,),
                )
            )
            continue

        # 折行标题的第二行短残片（如 '4.3 ...' 下的 'Generator'、'重点'）：字重字号与上行标题一致。
        compact_txt = re.sub(r"\s+", "", item.text)
        prev_title: Region | None = None
        for cand_r in reversed(single_regions):
            if cand_r.type is not RegionType.TITLE:
                continue
            gap_t = item.box.y0 - cand_r.box.y1
            if gap_t > max(8.0, body_size * 0.85):
                break
            if not (-2.5 <= gap_t <= max(8.0, body_size * 0.85)):
                continue
            t_size = median(
                [
                    sz
                    for ln in cand_r.lines
                    for c in ln.chars
                    if (sz := c.size) is not None and sz > 0 and not c.text.isspace()
                ]
                or [body_size]
            )
            if (
                compact_txt
                and len(compact_txt) <= 18
                and item.bold
                and abs(item.size - t_size) <= 1.8
                and not item.text.endswith(("。", ".", "，", ","))
                and -4.0 <= item.box.x0 - cand_r.box.x0 <= body_size * 2.6
            ):
                prev_title = cand_r
                break
        if prev_title is not None:
            single_regions.append(
                Region(
                    RegionType.TITLE,
                    item.box,
                    Evidence.RULE,
                    0.8,
                    reasons=("紧邻上方标题的同字重短折行，视为多行标题续行",),
                    lines=(item.line,),
                )
            )
            continue

        pending.append(item)

    # 极短孤立碎片（非页码、非列表符，如独立 1 字残片）标未定，避免污染正文。
    body_candidates: list[_TypedLine] = []
    for item in pending:
        compact = re.sub(r"\s+", "", item.text)
        if len(compact) <= 1 and not item.text.isdigit():
            single_regions.append(
                Region(
                    RegionType.UNDETERMINED,
                    item.box,
                    Evidence.RULE,
                    0.4,
                    reasons=("孤立单字符碎片，缺少上下文无法判定归属",),
                    lines=(item.line,),
                )
            )
        else:
            body_candidates.append(item)

    # 列表与正文分别做相邻聚合。
    list_mode = False
    current_group: list[_TypedLine] = []

    def flush_group() -> None:
        nonlocal current_group, list_mode
        if current_group:
            box = _union_all([it.box for it in current_group])
            assert box is not None
            lines_tuple = tuple(it.line for it in sorted(current_group, key=_line_sort_key))
            if list_mode:
                reasons = (
                    "连续列表标记行、左边缘对齐（行首模式："
                    + (current_group[0].text[:10] or "")
                    + "…）",
                )
                single_regions.append(
                    Region(
                        RegionType.LIST, box, Evidence.RULE, 0.8, reasons=reasons, lines=lines_tuple
                    )
                )
            else:
                gaps = [
                    round(current_group[i + 1].box.y0 - current_group[i].box.y1, 1)
                    for i in range(len(current_group) - 1)
                ]
                why = f"普通正文行聚合（{len(current_group)} 行，字号约 {body_size:.1f}pt" + (
                    f"，行间隙 {gaps[0]:.1f}pt 等）" if gaps else "）"
                )
                single_regions.append(
                    Region(
                        RegionType.BODY, box, Evidence.RULE, 0.85, reasons=(why,), lines=lines_tuple
                    )
                )
        current_group = []
        list_mode = False

    pending_sorted = _column_aware_line_order(body_candidates, relaxed=relaxed_sparse)
    for item in pending_sorted:
        is_list, _why_list = _is_list_line(item)
        if not current_group:
            current_group = [item]
            list_mode = is_list
            continue
        prev = current_group[-1]
        gap_y = item.box.y0 - prev.box.y1
        x_overlap = max(0.0, min(item.box.x1, prev.box.x1) - max(item.box.x0, prev.box.x0))
        min_w = max(1.0, min(item.box.width, prev.box.width))
        same_column = x_overlap / min_w >= 0.4 or abs(item.box.x0 - prev.box.x0) <= 6.0
        left_delta = abs(item.box.x0 - prev.box.x0)
        close_y = gap_y <= max(6.0, body_size * 1.1)
        cont_of_list = (
            list_mode
            and not is_list
            and -4.0 <= item.box.x0 - prev.box.x0 <= body_size * 2.5
            and gap_y <= max(6.0, body_size * 0.9)
            and item.box.width >= 30.0
            and len(re.sub(r"\s+", "", item.text)) >= 6
        )
        same_kind = (is_list == list_mode) or cont_of_list
        left_ok = left_delta <= (body_size * 2.5 if not is_list else 8.0)
        if same_column and close_y and same_kind and left_ok:
            current_group.append(item)
        else:
            flush_group()
            current_group = [item]
            list_mode = is_list
    flush_group()

    for ubox in unlabeled_figure_boxes:
        single_regions.append(
            Region(
                RegionType.UNDETERMINED,
                ubox,
                Evidence.RULE,
                0.45,
                reasons=("非标准图形组或几何证据不足的图形区域，留待版面模型判定",),
            )
        )
    for fidx, items in overlap_items_by_fig.items():
        if items:
            single_regions.append(
                Region(
                    RegionType.UNDETERMINED,
                    _union_all([it.box for it in items]) or figures[fidx],
                    Evidence.RULE,
                    0.4,
                    reasons=("文字与图片框重叠超过 50%，几何难以区分图内文字与正文",),
                    lines=tuple(it.line for it in items),
                )
            )

    # 合并相互重叠的 HEADER/FOOTER/CAPTION/FORMULA/TITLE 同类紧邻块（多行标题、多行公式）。
    # 注意必须并入前面已生成的 TABLE / FIGURE / SEAL 区域（它们不在 mergeable 内不会被误合并）。
    merged_regions = _merge_adjacent_typed([*regions, *single_regions], body_size)
    merged_regions = _postprocess_formulas(merged_regions, body_size, width)
    merged_regions = [*merged_regions, *toc_regions]
    non_seal = [r for r in merged_regions if r.type is not RegionType.SEAL]
    seal_regions = [r for r in merged_regions if r.type is RegionType.SEAL]
    order = order_boxes(
        [r.box for r in non_seal],
        page_width=width,
        page_height=height,
        relaxed=relaxed_sparse,
    )
    ordered_non_seal = [non_seal[i] for i in order]

    # 印章插入到与其位置最接近的阅读顺序位置（不影响正文文本相对顺序）。
    final_regions = list(ordered_non_seal)
    for seal_region in seal_regions:
        insert_at = len(final_regions)
        for pos, placed in enumerate(final_regions):
            if (placed.box.y0 + placed.box.y1) / 2 > (seal_region.box.y0 + seal_region.box.y1) / 2:
                insert_at = pos
                break
        final_regions.insert(insert_at, seal_region)

    body_line_boxes = [
        line.box
        for r in final_regions
        if r.type in (RegionType.BODY, RegionType.LIST, RegionType.TITLE)
        for line in r.lines
        if line.box is not None
    ]
    columns = max_columns_in_bands(body_line_boxes, relaxed=relaxed_sparse)
    return Page(
        index=index,
        width=width,
        height=height,
        regions=tuple(final_regions),
        kind=kind,
        columns=columns,
    )


def _column_aware_line_order(
    items: Sequence[_TypedLine], *, relaxed: bool = False
) -> list[_TypedLine]:
    if not items:
        return []
    ordered_indices = order_boxes([it.box for it in items], page_width=None, relaxed=relaxed)
    # 对行级排序结果按相邻同列段做温和稳定化：order_boxes 已处理多栏与跨栏标题。
    return [items[i] for i in ordered_indices]


def _merge_adjacent_typed(regions: list[Region], body_size: float) -> list[Region]:
    """把上下紧邻且左右重叠的同类单行区域（如多行公式、多行标题）合并为一个区域。"""
    mergeable = {
        RegionType.TITLE,
        RegionType.FORMULA,
        RegionType.CAPTION,
        RegionType.HEADER,
        RegionType.FOOTER,
        RegionType.LIST,
    }
    # 同类碎片先按 y 排序再合并，最后再由 order_boxes 统一排阅读顺序。
    ordered = sorted(regions, key=lambda r: (round(r.box.y0, 1), r.box.x0))
    merged: list[Region] = []
    for region in ordered:
        hit: int | None = None
        for idx in range(len(merged) - 1, -1, -1):
            prev = merged[idx]
            if prev.type != region.type or prev.type not in mergeable:
                continue
            gap_y = region.box.y0 - prev.box.y1
            limit = (
                max(8.0, body_size * 1.1)
                if region.type is not RegionType.HEADER and region.type is not RegionType.FOOTER
                else 6.0
            )
            x_overlap = max(0.0, min(prev.box.x1, region.box.x1) - max(prev.box.x0, region.box.x0))
            min_w = max(1.0, min(prev.box.width, region.box.width))
            title_size_ok = True
            if region.type is RegionType.TITLE:

                def _rsize(r: Region) -> float:
                    vals = [
                        sz
                        for ln in r.lines
                        for c in ln.chars
                        if (sz := c.size) is not None and sz > 0 and not c.text.isspace()
                    ]
                    return float(median(vals)) if vals else body_size

                s1, s2 = _rsize(prev), _rsize(region)
                title_size_ok = max(s1, s2) / max(0.5, min(s1, s2)) <= 1.3
            if (
                title_size_ok
                and -2.0 <= gap_y <= limit
                and (x_overlap / min_w >= 0.5 or abs(prev.box.x0 - region.box.x0) <= 12.0)
            ):
                hit = idx
                break
            if prev.box.y1 < region.box.y0 - limit - 20:
                break
        if hit is None:
            merged.append(region)
        else:
            prev = merged[hit]
            lines = tuple(
                sorted(
                    [*prev.lines, *region.lines],
                    key=lambda ln: (
                        round(ln.box.y0, 1) if ln.box else 0.0,
                        ln.box.x0 if ln.box else 0.0,
                    ),
                )
            )
            reasons = tuple(dict.fromkeys((*prev.reasons, *region.reasons)))
            merged[hit] = Region(
                type=prev.type,
                box=prev.box.union(region.box),
                evidence=Evidence.RULE,
                confidence=min(prev.confidence, region.confidence),
                reasons=reasons,
                lines=lines,
            )
    return merged


def _repeated_band_map(all_lines_by_page: Sequence[Sequence[Line]]) -> dict[str, str]:
    """复用 `page_header` 的重复带口径（至少 3 页、≥60% 页首/末行命中）。"""
    from ..converters.fidelity.page_header import MIN_PAGES, MIN_RATIO, band_key

    pages = len(all_lines_by_page)
    result: dict[str, str] = {}
    if pages < MIN_PAGES:
        return result
    edges: list[tuple[str | None, str | None]] = []
    for lines in all_lines_by_page:
        candidates = [
            (ln.box.y0, ln.box.y1, band_key(ln.text))
            for ln in lines
            if ln.box is not None and band_key(ln.text)
        ]
        # 过滤纯空格与过短无内容键。
        filtered = [c for c in candidates if re.search(r"[0-9A-Za-z\u4e00-\u9fff]", c[2])]
        if not filtered:
            edges.append((None, None))
            continue
        top = min(filtered, key=lambda c: c[0])[2]
        bottom = max(filtered, key=lambda c: c[1])[2]
        edges.append((top, bottom))
    threshold = max(MIN_PAGES, int(pages * MIN_RATIO + 0.5))
    for pos, where in ((0, "top"), (1, "bottom")):
        keys: list[str] = []
        for edge in edges:
            value = edge[pos]
            if value is not None:
                keys.append(value)
        counter: Counter[str] = Counter(keys)
        for key, count in counter.items():
            # 纯数字归一后为 '#' 的键不作为页眉页脚重复带（页码由专门规则处理）。
            if count >= threshold and key.strip("#"):
                result.setdefault(key, where)
    return result


def _non_empty_cell_stats(table: Any) -> tuple[int, int]:
    """返回 (含 ≥2 个非空格的行数, 非空单元格总数)，过滤只有 1 个碎片单元格的假表格。"""
    try:
        extracted = table.extract() or []
    except Exception:  # noqa: BLE001 - PyMuPDF 单元格抽取异常不阻断整页分区
        return (0, 0)
    rows_ok = 0
    cells = 0
    for row in extracted:
        filled = sum(1 for cell in row if cell and str(cell).strip())
        cells += filled
        if filled >= 2:
            rows_ok += 1
    return rows_ok, cells


def _table_boxes_for_page(page: Any, line_texts: Sequence[tuple[Box, str]] = ()) -> list[Box]:
    """基于线框策略 + 横向框线带（三线表）的表格区域外框检测。

    不复用 `strategy="text"` 全页回退：实测会把普通多栏/换行正文拼成几十列的假表格。
    """
    from ..converters.form_layout_geometry import _collect_rules
    from .page_tables import is_chart_like_table

    boxes: list[Box] = []
    try:
        horizontal, vertical = _collect_rules(page)
    except (AttributeError, RuntimeError, ValueError, TypeError):
        horizontal, vertical = [], []

    def _horizontal_support(b: Box) -> int:
        """候选框 y 范围内覆盖候选宽度 ≥55% 的水平线数量（剔除孤立框/卡片边）。"""
        ys = {
            round(r.pos, 1)
            for r in horizontal
            if b.y0 - 3 <= r.pos <= b.y1 + 3
            and min(b.x1, r.end) - max(b.x0, r.start) >= b.width * 0.55
        }
        return len(ys)

    # 1) PyMuPDF 线框策略（只保留 ≥2×2 且有多行多格文字与横线支撑的表格）。
    try:
        found = page.find_tables()
        for table in found.tables:
            rows = getattr(table, "row_count", 0)
            cols = getattr(table, "col_count", 0)
            x0, y0, x1, y1 = (float(v) for v in table.bbox)
            if rows < 2 or cols < 2 or x1 - x0 < 40 or y1 - y0 < 18:
                continue
            cand = Box(x0, y0, x1, y1)
            rows_ok, _cells = _non_empty_cell_stats(table)
            # 多色窄条柱状图/条形图（只填充无描边也算）不是表格；避免图内
            # 坐标轴标签被 find_tables 当成网格表。
            if is_chart_like_table(page, cand, text_units=_cells):
                continue
            # 2 行小表允许 1 行多格，但必须确有文字且有横线包围。
            if rows_ok < 1 and _non_empty_cell_stats(table)[1] < 2:
                continue
            if rows >= 3 and rows_ok < 2:
                continue
            if _horizontal_support(cand) < 2 and rows_ok < 2:
                continue
            boxes.append(cand)
    except (AttributeError, RuntimeError, ValueError, TypeError):
        pass

    # 2) 横向框线带补充三线表等 find_tables 漏检表格：横线左右端点需对齐，避免把并排卡片边框拼成大表。
    _BAND_BREAK_RE = re.compile(
        r"^\s*(?:表\s*[0-9０-９一二三四五六七八九十]+|Table\s+\d+[.:]?|Figure\s+\d+[.:]?|"
        r"[一二三四五六七八九十]{1,3}、|第[一二三四五六七八九十\d]{1,8}[章节条])"
    )
    try:
        h_long = [r for r in horizontal if r.length >= max(50.0, page.rect.width * 0.12)]
        groups: list[list[Any]] = []
        for rule in sorted(h_long, key=lambda r: r.pos):
            hit_idx: int | None = None
            for gi, group in enumerate(groups):
                g_left = min(r.start for r in group)
                g_right = max(r.end for r in group)
                prev_pos = group[-1].pos
                dy = rule.pos - prev_pos
                # 已有 ≥2 条横线的带可跨 48–120pt 的多行换行单元格，但带内须有 ≥2 个横向列簇的文字。
                max_dy = 120.0 if len(group) >= 2 else 48.0
                if not (
                    abs(rule.start - g_left) <= 22.0
                    and abs(rule.end - g_right) <= 22.0
                    and -1.0 <= dy <= max_dy
                ):
                    continue
                if dy > 16.0:
                    inner = [
                        (lb, txt)
                        for lb, txt in line_texts
                        if prev_pos + 1 < (lb.y0 + lb.y1) / 2 < rule.pos - 1
                        and lb.x1 > g_left
                        and lb.x0 < g_right
                    ]
                    has_break_text = any(_BAND_BREAK_RE.match(txt) for _lb, txt in inner)
                    if has_break_text:
                        continue
                    if dy > 48.0:
                        # 多行单元格区间内应存在多列文本（≥2 个相距 25pt 以上的左边界簇，且 ≥4 行碎片）。
                        xs = sorted(lb.x0 for lb, txt in inner if txt.strip())
                        clusters: list[float] = []
                        for xv in xs:
                            if not clusters or xv - clusters[-1] > 25.0:
                                clusters.append(xv)
                        if len(xs) < 4 or len(clusters) < 2:
                            continue
                hit_idx = gi
                break
            if hit_idx is None:
                groups.append([rule])
            else:
                groups[hit_idx].append(rule)

        for group in groups:
            if len(group) < 3:
                continue
            left_edge = min(r.start for r in group)
            right_edge = max(r.end for r in group)
            y0, y1 = min(r.pos for r in group), max(r.pos for r in group)
            if right_edge - left_edge < 60 or y1 - y0 < 22:
                continue
            cand = Box(left_edge, y0, right_edge, y1)
            cross_v = [
                r
                for r in vertical
                if left_edge - 4 <= r.pos <= right_edge + 4
                and min(r.end, y1) - max(r.start, y0) >= (y1 - y0) * 0.4
            ]
            # 若已有线框表覆盖该区域则不重复新建，也不把相邻多个表 union 成跨标题大框。
            merged_existing = False
            for existing in boxes:
                x_ov = max(0.0, min(existing.x1, cand.x1) - max(existing.x0, cand.x0))
                y_ov = max(0.0, min(existing.y1, cand.y1) - max(existing.y0, cand.y0))
                if x_ov > 20 and y_ov >= min(existing.height, cand.height) * 0.4:
                    merged_existing = True
                    break
            if merged_existing:
                continue

            clip = (left_edge - 2, y0 - 2, right_edge + 2, y1 + 2)
            strategy_kwargs = (
                {"vertical_strategy": "lines", "horizontal_strategy": "lines"}
                if len(cross_v) >= 2
                else {"vertical_strategy": "text", "horizontal_strategy": "lines"}
            )
            try:
                local = page.find_tables(clip=clip, **strategy_kwargs)
            except (AttributeError, RuntimeError, ValueError, TypeError):
                continue
            verified = False
            verified_cells = 1
            for t in local.tables:
                if getattr(t, "row_count", 0) < 2 or getattr(t, "col_count", 0) < 2:
                    continue
                rows_ok, cells = _non_empty_cell_stats(t)
                if rows_ok >= 2 or (len(cross_v) >= 2 and cells >= 4 and rows_ok >= 1):
                    verified = True
                    verified_cells = max(cells, 1)
                    break
            if verified and not is_chart_like_table(page, cand, text_units=verified_cells):
                boxes.append(cand)
    except (AttributeError, RuntimeError, ValueError, TypeError, IndexError):
        pass
    # 按表框内部的章节标题/图题文字断开相邻表（避免把标题行上方的表与下方的表并成跨标题大框）。
    boxes = _split_boxes_at_section_text(boxes, line_texts)
    # 3) 纯扫描/图片表格页（几乎无矢量框线、图元极少）补充光栅网格线检测。
    boxes.extend(_raster_grid_table_boxes(page, line_texts, len(horizontal), len(vertical)))
    boxes = _split_boxes_at_section_text(boxes, line_texts)
    return _merge_boxes(boxes, gap_x=2.0, gap_y=1.5)


_SECTION_SPLIT_RE = re.compile(
    r"^\s*(?:[一二三四五六七八九十]{1,3}、|第[一二三四五六七八九十\d]{1,8}[章节条]|"
    r"(?:表|Table)\s*[0-9０-９]+|(?:图|Figure)\s*[0-9０-９]+)"
)


def _split_boxes_at_section_text(
    boxes: Sequence[Box], line_texts: Sequence[tuple[Box, str]]
) -> list[Box]:
    result: list[Box] = []
    for b in boxes:
        cuts: list[tuple[float, float]] = []
        for lb, txt in line_texts:
            cy = (lb.y0 + lb.y1) / 2
            if not (b.y0 + 14 < cy < b.y1 - 14) or not _SECTION_SPLIT_RE.match(txt):
                continue
            x_ov = max(0.0, min(b.x1, lb.x1) - max(b.x0, lb.x0))
            if x_ov >= min(b.width, lb.width) * 0.3:
                cuts.append((lb.y0 - 4.0, lb.y1 + 4.0))
        pieces = [b]
        for top_cut, bot_cut in sorted(cuts):
            next_pieces: list[Box] = []
            for p in pieces:
                if top_cut > p.y0 + 18 and bot_cut < p.y1 - 18:
                    next_pieces.append(Box(p.x0, p.y0, p.x1, top_cut))
                    next_pieces.append(Box(p.x0, bot_cut, p.x1, p.y1))
                else:
                    next_pieces.append(p)
            pieces = next_pieces
        result.extend(p for p in pieces if p.height >= 20)
    return result


def _runs_from_bool_row(row: Any, min_len_px: int) -> list[tuple[int, int]]:
    import numpy as np

    padded = np.concatenate(([0], row.astype(np.int8), [0]))
    diff = np.diff(padded)
    starts = np.flatnonzero(diff == 1)
    ends = np.flatnonzero(diff == -1)
    return [(int(s), int(e)) for s, e in zip(starts, ends, strict=True) if int(e - s) >= min_len_px]


def _raster_grid_table_boxes(
    page: Any,
    line_texts: Sequence[tuple[Box, str]],
    vector_h_count: int,
    vector_v_count: int,
) -> list[Box]:
    """纯扫描表单的光栅框线检测：仅在矢量框线极稀疏时启用，并要求强多格文字与外围竖线支撑。"""
    if vector_h_count >= 6 and vector_v_count >= 3:
        return []
    try:
        import numpy as np
    except ImportError:
        return []
    try:
        drawings = list(page.get_drawings())
    except (AttributeError, RuntimeError, ValueError, TypeError):
        drawings = []
    if len(drawings) >= 12:
        return []
    pw, ph = float(page.rect.width), float(page.rect.height)
    try:
        pix = page.get_pixmap(dpi=120, alpha=False)
    except (RuntimeError, ValueError):
        return []
    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    if arr.shape[2] < 3:
        return []
    # 取 RGB 最大值通道 <250：浅灰网格线（约 244）为前景，白色底（255）与红/蓝彩色曲线（单通道 255）为底色。
    gray_max = arr[:, :, :3].max(axis=2)
    mask = gray_max < 250
    scale = pw / pix.width

    h_segs: list[Box] = []
    min_h_px = int(max(120.0, pw * 0.3) / scale)
    raw_h: list[tuple[float, float, float]] = []
    for py in range(pix.height):
        for s, e in _runs_from_bool_row(mask[py], min_h_px):
            raw_h.append((py * scale, s * scale, e * scale))
    # 聚合同一 y（±3pt）且左右端对齐的水平线段，过滤超厚色块。
    h_groups: list[list[tuple[float, float, float]]] = []
    for seg in sorted(raw_h, key=lambda t: (t[1], t[2], t[0])):
        placed = False
        for grp in h_groups:
            if (
                abs(seg[0] - np.median([x[0] for x in grp[-6:]])) <= 3.0
                and abs(seg[1] - grp[0][1]) <= 10.0
                and abs(seg[2] - grp[0][2]) <= 10.0
            ):
                grp.append(seg)
                placed = True
                break
        if not placed:
            h_groups.append([seg])
    for grp in h_groups:
        ys = [t[0] for t in grp]
        if max(ys) - min(ys) <= 4.5:
            h_segs.append(Box(min(t[1] for t in grp), min(ys), max(t[2] for t in grp), max(ys)))

    min_v_px = int(50.0 / scale)
    raw_v: list[tuple[float, float, float]] = []
    for px in range(pix.width):
        for s, e in _runs_from_bool_row(mask[:, px], min_v_px):
            raw_v.append((px * scale, s * scale, e * scale))
    v_groups: list[list[tuple[float, float, float]]] = []
    for seg in sorted(raw_v, key=lambda t: (t[1], t[2], t[0])):
        placed = False
        for grp in v_groups:
            if (
                abs(seg[1] - grp[-1][1]) <= 14.0
                and abs(seg[0] - np.median([x[0] for x in grp[-5:]])) <= 3.5
                and abs(seg[2] - grp[0][2]) <= 35.0
            ):
                grp.append(seg)
                placed = True
                break
        if not placed:
            v_groups.append([seg])
    v_segs: list[Box] = []
    for grp in v_groups:
        xs = [t[0] for t in grp]
        if max(xs) - min(xs) <= 5.0:
            v_segs.append(Box(min(xs), min(t[1] for t in grp), max(xs), max(t[2] for t in grp)))

    # 通栏横线（左右端点与带外边缘一致）按「左右外框竖线同时连续贯通纵向间距」串成主行带。
    # 这样既能跨过单元格内局部短横线和大合并单元格（行高 >50pt），又能在两张独立表之间断开。
    # 预过滤出页级通栏横线（剔除单元格内部局部短横线，避免宽扁子行打散主行带）。
    if not h_segs:
        return []
    max_hw = max(b.width for b in h_segs)
    wide_h = [b for b in h_segs if b.width >= max_hw * 0.94]
    if wide_h:
        h_segs = wide_h

    def _v_bridges(x_target: float, ya: float, yb: float) -> bool:
        return any(
            abs(v.x0 - x_target) <= 8.0 and v.y0 <= ya + 4.0 and v.y1 >= yb - 4.0 for v in v_segs
        )

    ordered_h = sorted(h_segs, key=lambda b: b.y0)
    bands: list[list[Box]] = []
    for rule in ordered_h:
        if not bands:
            bands.append([rule])
            continue
        prev = bands[-1][-1]
        gap_y = rule.y0 - prev.y1
        # 与当前带最后一条线左/右端点基本对齐才视为同一表的通栏行线。
        left_aligned = abs(rule.x0 - prev.x0) <= 14.0
        right_aligned = abs(rule.x1 - prev.x1) <= 14.0
        gl = min(prev.x0, rule.x0)
        gr = max(prev.x1, rule.x1)
        if (
            left_aligned
            and right_aligned
            and -0.5 <= gap_y <= 220.0
            and _v_bridges(gl, prev.y0, rule.y0)
            and _v_bridges(gr, prev.y0, rule.y0)
        ):
            bands[-1].append(rule)
        else:
            bands.append([rule])

    out: list[Box] = []
    for bgrp in bands:
        if len(bgrp) < 4:
            continue
        x0 = min(r.x0 for r in bgrp)
        x1 = max(r.x1 for r in bgrp)
        y0, y1 = bgrp[0].y0, bgrp[-1].y0
        cand = Box(x0, y0, x1, y1)
        if cand.width < 120 or cand.height < 40 or cand.height > ph * 0.88:
            continue
        if cand.width * cand.height > pw * ph * 0.75:
            continue
        # 外围左右竖框线支撑（各跨候选高度 ≥65%）。
        left_v = sum(
            1
            for v in v_segs
            if abs(v.x0 - x0) <= 8 and min(v.y1, y1) - max(v.y0, y0) >= (y1 - y0) * 0.65
        )
        right_v = sum(
            1
            for v in v_segs
            if abs(v.x1 - x1) <= 8 and min(v.y1, y1) - max(v.y0, y0) >= (y1 - y0) * 0.65
        )
        if not (left_v and right_v):
            continue
        inside = [
            (lb, txt)
            for lb, txt in line_texts
            if cand.x0 < (lb.x0 + lb.x1) / 2 < cand.x1 and cand.y0 < (lb.y0 + lb.y1) / 2 < cand.y1
        ]
        if len(inside) < 8:
            continue
        out.append(cand)
    return out


def _vector_figure_boxes_for_page(page: Any, table_boxes: Sequence[Box]) -> list[Box]:
    """从矢量绘图对象（曲线、小矩形等）聚类出流程图/结构图等非位图图形区域。"""
    try:
        drawings = list(page.get_drawings())
    except (RuntimeError, ValueError, TypeError):
        return []
    page_w, page_h = float(page.rect.width), float(page.rect.height)
    page_area = max(1.0, page_w * page_h)
    rects: list[Box] = []
    for drawing in drawings:
        rect = drawing.get("rect")
        if rect is None:
            continue
        b = Box(float(rect.x0), float(rect.y0), float(rect.x1), float(rect.y1))
        if b.width < 4 or b.height < 4 or b.width * b.height > page_area * 0.2:
            continue
        # 细长直线（表线、下划线、分栏线）不参与矢量图聚类。
        if b.height <= 1.5 or b.width <= 1.5:
            continue
        items = drawing.get("items") or []
        has_curve = any(isinstance(it, tuple) and it and it[0] == "c" for it in items)
        has_quad = any(isinstance(it, tuple) and it and it[0] in ("re", "qu") for it in items)
        if not (has_curve or has_quad):
            continue
        center_x, center_y = (b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2
        if any(t.x0 <= center_x <= t.x1 and t.y0 <= center_y <= t.y1 for t in table_boxes):
            continue
        rects.append(b)

    # 连通聚类：横、纵间距均 ≤ 14pt 的图形对象归为同一图形组。
    clusters: list[list[Box]] = []
    for b in rects:
        matched: list[int] = []
        for idx, group in enumerate(clusters):
            gb = _union_all(group)
            if gb is None:
                continue
            gx = max(0.0, max(gb.x0, b.x0) - min(gb.x1, b.x1))
            gy = max(0.0, max(gb.y0, b.y0) - min(gb.y1, b.y1))
            if gx <= 14.0 and gy <= 14.0:
                matched.append(idx)
        if not matched:
            clusters.append([b])
            continue
        first = matched[0]
        merged_group = [*clusters[first], b]
        for idx in reversed(matched[1:]):
            merged_group.extend(clusters[idx])
            clusters.pop(idx)
        # 聚类扩张后可能连上其他组，反复合并直到收敛。
        clusters[first] = merged_group
        changed = True
        while changed:
            changed = False
            gb = _union_all(clusters[first])
            assert gb is not None
            for idx in range(len(clusters) - 1, first, -1):
                ob = _union_all(clusters[idx])
                assert ob is not None
                gx = max(0.0, max(gb.x0, ob.x0) - min(gb.x1, ob.x1))
                gy = max(0.0, max(gb.y0, ob.y0) - min(gb.y1, ob.y1))
                if gx <= 14.0 and gy <= 14.0:
                    clusters[first].extend(clusters.pop(idx))
                    changed = True
    result: list[Box] = []
    for group in clusters:
        if len(group) < 6:
            continue
        ubox = _union_all(group)
        if ubox is not None and ubox.width >= 50 and ubox.height >= 30:
            result.append(ubox)
    return result


def _seal_boxes_for_page(page: Any) -> list[Box]:
    """检测红色印章（圆形公章、椭圆监制章、压字落款章），过滤实心红 logo、彩色装饰和橙色文字。"""
    try:
        import cv2
        import numpy as np
    except ImportError:
        return []
    try:
        pix = page.get_pixmap(dpi=72, alpha=False)
    except (RuntimeError, ValueError):
        return []
    if pix.width <= 0 or pix.height <= 0 or not pix.samples:
        return []
    arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    r = arr[:, :, 0].astype(np.int16)
    g = arr[:, :, 1].astype(np.int16)
    b = arr[:, :, 2].astype(np.int16)
    red_bool = (
        (r >= _SEAL_RED_LEVEL) & (r - g >= _SEAL_RED_DOMINANCE) & (r - b >= _SEAL_RED_DOMINANCE)
    )
    if int(red_bool.sum()) < 120:
        return []
    scale = page.rect.width / pix.width

    def _eval_window(px0: int, py0: int, px1: int, py1: int) -> tuple[float, Box] | None:
        bw_pt, bh_pt = (px1 - px0) * scale, (py1 - py0) * scale
        if not (
            38 <= bw_pt <= 280 and 38 <= bh_pt <= 280 and 0.55 <= bw_pt / max(1.0, bh_pt) <= 1.95
        ):
            return None
        pm = red_bool[py0:py1, px0:px1]
        if pm.size == 0 or int(pm.sum()) < 50:
            return None
        pr, pg, pb = r[py0:py1, px0:px1], g[py0:py1, px0:px1], b[py0:py1, px0:px1]
        red_frac = float(pm.mean())
        ih, iw = py1 - py0, px1 - px0
        inner = float(
            pm[
                int(ih * 0.24) : ih - int(ih * 0.24),
                int(iw * 0.24) : iw - int(iw * 0.24),
            ].mean()
        )
        sat = (np.maximum(np.maximum(pr, pg), pb) - np.minimum(np.minimum(pr, pg), pb)) > 45
        non_red_sat = float((sat & ~pm).mean())
        g_minus_b = float((pg - pb)[pm].mean())
        # 红章油墨：r 高且 g≈b（g-b 接近 0；橙色文字 g-b 很大），环形空心（中心红占比不高于外环）。
        if not (0.08 <= red_frac <= 0.34 and inner <= 0.38):
            return None
        if non_red_sat > 0.16 or g_minus_b > 28.0:
            return None
        yy, xx = np.mgrid[-1 : 1 : complex(0, max(1, ih)), -1 : 1 : complex(0, max(1, iw))]
        rad = np.sqrt(xx**2 + yy**2)
        ring_band = (rad >= 0.62) & (rad <= 1.0)
        center_band = rad < 0.34
        rf_ring = float(pm[ring_band].mean()) if ring_band.any() else 0.0
        rf_center = float(pm[center_band].mean()) if center_band.any() else 0.0
        if rf_ring < max(0.11, rf_center * 0.85):
            return None
        score = rf_ring * 0.65 + red_frac * 0.35
        return score, Box(x0=px0 * scale, y0=py0 * scale, x1=px1 * scale, y1=py1 * scale)

    scored: list[tuple[float, Box]] = []
    # A) 10pt 网格连通域直接外接框（覆盖完整落在独立连通域中的公章）。
    cell = 10
    rows = (pix.height + cell - 1) // cell
    cols = (pix.width + cell - 1) // cell
    grid = np.zeros((rows, cols), dtype=np.uint8)
    for gy in range(rows):
        for gx in range(cols):
            patch = red_bool[
                gy * cell : min(pix.height, (gy + 1) * cell),
                gx * cell : min(pix.width, (gx + 1) * cell),
            ]
            if patch.size and float(patch.mean()) >= 0.12:
                grid[gy, gx] = 1
    n, _lab, stats, _ = cv2.connectedComponentsWithStats(grid, connectivity=8)
    for i in range(1, n):
        gx, gy, gw, gh = (int(v) for v in stats[i, :4])
        res = _eval_window(
            gx * cell,
            gy * cell,
            min(pix.width, (gx + gw) * cell),
            min(pix.height, (gy + gh) * cell),
        )
        if res is not None:
            scored.append(res)

    # B) 椭圆监制章常与红色发票标题交成宽扁大连通域：外圈上下高度不变，用保高滑窗提取最佳环框。
    n2, _l2, st2, _ = cv2.connectedComponentsWithStats(red_bool.astype(np.uint8), connectivity=8)
    for i in range(1, n2):
        x, y, w, h = (int(v) for v in st2[i, :4])
        bw_pt, bh_pt = w * scale, h * scale
        if not (38 <= bh_pt <= 160 and bw_pt > bh_pt * 1.75 and bw_pt < 360):
            continue
        best: tuple[float, Box] | None = None
        for asp in (1.0, 1.2, 1.45):
            win_w = h * asp
            cx_min, cx_max = x + win_w * 0.42, x + w - win_w * 0.42
            steps = max(1, int((cx_max - cx_min) / max(4.0, h * 0.08)))
            for s in range(steps + 1):
                cx = cx_min + (cx_max - cx_min) * s / steps
                px0 = max(0, int(round(cx - win_w / 2)))
                px1 = min(pix.width, int(round(cx + win_w / 2)))
                py0, py1 = max(0, y - int(h * 0.06)), min(pix.height, y + int(h * 1.06))
                res = _eval_window(px0, py0, px1, py1)
                if res is not None and (best is None or res[0] > best[0]):
                    best = res
        if best is not None:
            scored.append(best)

    def _iou(a: Box, b_box: Box) -> float:
        ix0, iy0 = max(a.x0, b_box.x0), max(a.y0, b_box.y0)
        ix1, iy1 = min(a.x1, b_box.x1), min(a.y1, b_box.y1)
        inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
        return inter / max(1e-6, a.width * a.height + b_box.width * b_box.height - inter)

    def _overlap_min(a: Box, b_box: Box) -> float:
        ix0, iy0 = max(a.x0, b_box.x0), max(a.y0, b_box.y0)
        ix1, iy1 = min(a.x1, b_box.x1), min(a.y1, b_box.y1)
        inter = max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)
        return inter / max(1e-6, min(a.width * a.height, b_box.width * b_box.height))

    scored.sort(key=lambda t: -t[0])
    kept: list[Box] = []
    for _sc, cand_box in scored:
        if any(_iou(cand_box, kb) > 0.3 or _overlap_min(cand_box, kb) > 0.45 for kb in kept):
            continue
        kept.append(cand_box)
    return kept


def extract_page_layout(
    page: Any,
    index: int,
    *,
    cache: SourceTextCache | None = None,
    ocr_page: OcrPage | None = None,
    repeated_bands: Mapping[str, str] | None = None,
    page_kind: PageKind | None = None,
    prepared_lines: Sequence[Line] | None = None,
    relaxed_columns: bool = False,
) -> Page:
    """从 PyMuPDF 页面对象提取几何特征并调用 `segment_page`（供单页或整份调用）。"""
    width = float(page.rect.width)
    height = float(page.rect.height)
    if prepared_lines is not None:
        lines = list(prepared_lines)
    elif ocr_page is not None:
        lines = []
        for ocr_line in ocr_page.boxes:
            chars = chars_from_ocr_line(ocr_line, ocr_page.geometry)
            if chars and "".join(ch.text for ch in chars).strip():
                lines.append(Line(chars=chars))
    else:
        lines = []
        rawdict = cache.page_rawdict(index) if cache is not None else page.get_text("rawdict")
        for block in rawdict.get("blocks", ()):
            if block.get("type") != 0:
                continue
            for raw_line in block.get("lines", ()):
                chars = chars_from_rawdict({"blocks": [{"type": 0, "lines": [raw_line]}]})
                if chars and "".join(ch.text for ch in chars).strip():
                    lines.append(Line(chars=chars))

    text_dict = cache.page_dict(index) if cache is not None else page.get_text("dict")
    image_boxes: list[Box] = []
    for block in text_dict.get("blocks", ()):
        if block.get("type") == 1 and block.get("bbox"):
            x0, y0, x1, y1 = (float(v) for v in block["bbox"])
            box = Box(
                max(0.0, min(x0, x1)),
                max(0.0, min(y0, y1)),
                min(width, max(x0, x1)),
                min(height, max(y0, y1)),
            )
            if box.width >= 12 and box.height >= 12:
                image_boxes.append(box)

    # 表格与矢量图框来自页面矢量层：即便文字行来自 OCR，框线/矢量绘图证据依然有效。
    line_texts = [(ln.box, ln.text) for ln in lines if ln.box is not None]
    table_boxes = _table_boxes_for_page(page, line_texts)
    vector_boxes = _vector_figure_boxes_for_page(page, table_boxes)
    seal_boxes = _seal_boxes_for_page(page)
    return segment_page(
        index=index,
        width=width,
        height=height,
        lines=lines,
        image_boxes=image_boxes,
        vector_figure_boxes=vector_boxes,
        table_boxes=table_boxes,
        seal_boxes=seal_boxes,
        repeated_bands=repeated_bands,
        kind=page_kind,
        relaxed_columns=relaxed_columns,
    )


def build_document_layout(
    path: Path,
    *,
    ocr_pages: Mapping[int, OcrPage] | None = None,
    sample_limit: int | None = None,
    relaxed_columns: bool = False,
) -> DocumentModel:
    """对整份 PDF 做几何版面分区与阅读顺序，返回 `DocumentModel`。

    `ocr_pages` 可选传入按页索引给出的 OCR 结果（用于无文本层扫描件）；不传时按 PDF 文本层。
    页面分类 `kind` 复用 `fidelity/profiler.py`。
    """
    from ..converters.fidelity import profiler as page_profiler
    from ..converters.source_cache import SourceTextCache

    pdf_path = Path(path)
    with SourceTextCache(pdf_path) as cache:
        total = cache.page_count
        count = min(total, sample_limit) if sample_limit is not None else total
        profile = page_profiler.profile_document(pdf_path, sample_limit=count, cache=cache)
        kinds: dict[int, PageKind] = {p.index: PageKind(p.kind.value) for p in profile.pages}

        # 预取每页文本行用于跨页页眉页脚归一统计，同时复用给各页分区，避免重复提取。
        text_lines_by_page: list[Sequence[Line]] = []
        raw_line_cache: dict[int, list[Line]] = {}
        for i in range(count):
            if ocr_pages and i in ocr_pages:
                ls = [
                    Line(chars=line_chars)
                    for ocr_item in ocr_pages[i].boxes
                    if ocr_item.bbox is not None
                    and (line_chars := chars_from_ocr_line(ocr_item, ocr_pages[i].geometry))
                    and "".join(ch.text for ch in line_chars).strip()
                ]
            else:
                rawdict = cache.page_rawdict(i)
                ls = []
                for block in rawdict.get("blocks", ()):
                    if block.get("type") != 0:
                        continue
                    for raw_line in block.get("lines", ()):
                        chars: tuple[CharBox, ...] = chars_from_rawdict(
                            {"blocks": [{"type": 0, "lines": [raw_line]}]}
                        )
                        if chars and "".join(ch.text for ch in chars).strip():
                            ls.append(Line(chars=chars))
            raw_line_cache[i] = ls
            text_lines_by_page.append(ls)
        repeated = _repeated_band_map(text_lines_by_page)

        pages: list[Page] = []
        for i in range(count):
            page = cache.document[i]
            page_layout = extract_page_layout(
                page,
                i,
                cache=cache,
                ocr_page=ocr_pages[i] if ocr_pages and i in ocr_pages else None,
                repeated_bands=repeated,
                page_kind=kinds.get(i),
                prepared_lines=raw_line_cache[i],
                relaxed_columns=relaxed_columns,
            )
            pages.append(page_layout)
        return DocumentModel(pages=tuple(pages), source_name=pdf_path.name)
