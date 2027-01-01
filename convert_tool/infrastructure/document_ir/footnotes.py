"""页底脚注识别与正文引用对应。

脚注的版面特征：位于页底、字号小于正文，并以 ``[1]``、``①``、``*`` 等标记开头。
正文中通常存在同标记的上标 run（字号明显小于正文）。本模块只在**同页**内把页底
标记行与正文上标 run 对应起来，找不到正文引用的页底标记行保持原来的页脚处理。

纯函数，不读写文件；由 ``assemble`` 在段落块生成之后调用。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import replace
from statistics import median

from .model import Footnote, Paragraph, ParagraphRole, Region, RegionType

#: 页底脚注行开头的标记：方括号数字、圈号数字、Unicode 上标数字、常见注号。
FOOTNOTE_MARKER_RE = re.compile(r"^\s*(\[\d{1,3}\]|[①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳]|[¹²³⁴⁵⁶⁷⁸⁹⁰]+|[*†‡§¶])")

_SUPERSCRIPT_DIGITS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
_SUPERSCRIPT_LOWER = {
    "⁰": "0",
    "¹": "1",
    "²": "2",
    "³": "3",
    "⁴": "4",
    "⁵": "5",
    "⁶": "6",
    "⁷": "7",
    "⁸": "8",
    "⁹": "9",
}


def footnote_marker(text: str) -> str | None:
    """返回行首脚注标记；没有标记返回 ``None``。"""
    match = FOOTNOTE_MARKER_RE.match(text or "")
    return match.group(1) if match else None


def footnote_body(text: str) -> str:
    """去掉行首脚注标记后的脚注正文。"""
    match = FOOTNOTE_MARKER_RE.match(text or "")
    if not match:
        return (text or "").strip()
    return text[match.end() :].strip()


def _reference_tokens(marker: str) -> list[tuple[str, bool]]:
    """把脚注标记换成正文中可能出现的上标文本：(文本, 是否要求小字号)。"""
    stripped = marker.strip()
    if stripped.startswith("[") and stripped.endswith("]"):
        digits = stripped[1:-1]
        tokens: list[tuple[str, bool]] = [(stripped, False), (digits, True)]
        converted = "".join(
            next((k for k, v in _SUPERSCRIPT_LOWER.items() if v == ch), ch) for ch in digits
        )
        tokens.append((converted, True))
        return tokens
    if stripped and all(ch in set(_SUPERSCRIPT_DIGITS.keys()) for ch in stripped):
        return [(stripped, True), (stripped.translate(_SUPERSCRIPT_DIGITS), True)]
    return [(stripped, False)]


def _paragraph_sizes(paragraph: Paragraph) -> list[float]:
    return [float(run.size) for run in paragraph.runs if run.size and run.size > 0]


def _page_body_size(regions: Sequence[Region]) -> float:
    sizes: list[float] = []
    for region in regions:
        if region.type not in (RegionType.BODY, RegionType.TITLE):
            continue
        paragraph = region.block
        if isinstance(paragraph, Paragraph):
            sizes.extend(_paragraph_sizes(paragraph))
    return float(median(sizes)) if sizes else 0.0


def _matches_reference_run(
    run_text: str, run_size: float | None, tokens: list[tuple[str, bool]], body_size: float
) -> bool:
    text = run_text.strip()
    if not text:
        return False
    for token, need_small in tokens:
        if text != token:
            continue
        if not need_small:
            return True
        if run_size is not None and body_size > 0 and run_size <= body_size * 0.85:
            return True
    return False


def _find_reference(
    regions: Sequence[Region], marker: str, body_size: float
) -> tuple[int, int] | None:
    """在本页脚注之前的正文段落中查找匹配上标 run，返回 (区域下标, run 下标)。"""
    tokens = _reference_tokens(marker)
    for region_index in range(len(regions) - 1, -1, -1):
        region = regions[region_index]
        if region.type not in (RegionType.BODY, RegionType.TITLE):
            continue
        paragraph = region.block
        if not isinstance(paragraph, Paragraph):
            continue
        for run_index in range(len(paragraph.runs) - 1, -1, -1):
            run = paragraph.runs[run_index]
            if _matches_reference_run(run.text, run.size, tokens, body_size):
                return region_index, run_index
    return None


def attach_footnotes(regions: list[Region], page_index: int) -> list[Region]:
    """把本页页底脚注行与正文上标引用对应，返回更新后的区域列表。

    - 仅处理 ``RegionType.FOOTER`` 且行首带脚注标记、正文同页存在匹配上标 run 的行；
    - 命中的区域转为 ``RegionType.FOOTNOTE`` / ``ParagraphRole.FOOTNOTE``，并在锚点
      段落的 ``footnotes`` 中记录标记、脚注段落和引用 run 下标；
    - 未命中正文的行保持页脚分类不变（宁可不提升，也不误删正文）。
    """
    result = list(regions)
    body_size = _page_body_size(result)
    if body_size <= 0:
        return result
    for candidate_index, region in enumerate(tuple(result)):
        if region.type is not RegionType.FOOTER:
            continue
        block = region.block
        if isinstance(block, Paragraph):
            text = block.text
        else:
            text = " ".join(line.text for line in region.lines).strip()
        marker = footnote_marker(text)
        if marker is None:
            continue
        found = _find_reference(result[:candidate_index], marker, body_size)
        if found is None:
            continue
        anchor_index, run_index = found
        anchor = result[anchor_index]
        anchor_paragraph = anchor.block
        if not isinstance(anchor_paragraph, Paragraph):
            continue
        if isinstance(block, Paragraph):
            footnote_paragraph = replace(block, role=ParagraphRole.FOOTNOTE)
        else:
            from .paragraphs import lines_to_paragraph

            footnote_paragraph = lines_to_paragraph(
                list(region.lines), page=page_index, role=ParagraphRole.FOOTNOTE
            )
        footnote = Footnote(marker=marker, paragraph=footnote_paragraph, reference_run=run_index)
        footnotes = tuple(
            sorted(
                (*anchor_paragraph.footnotes, footnote),
                key=lambda item: (item.reference_run, item.marker),
            )
        )
        result[anchor_index] = replace(anchor, block=replace(anchor_paragraph, footnotes=footnotes))
        result[candidate_index] = replace(
            region, type=RegionType.FOOTNOTE, block=footnote_paragraph
        )
    return result
