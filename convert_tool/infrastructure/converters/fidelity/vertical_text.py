"""竖排（旋转 90°）中文补回。

为什么需要：表格里竖着排的表头（「考生入场」「考场记录」）在 PDF 文本层是**逐字成行**的，
每行一个汉字、方向 `dir=(0,1)`。pdf2docx 只处理横排行，这类文字整块不进产物——四/六级
监考规程两份样本的字符召回卡在 0.985，缺的 20 来个字全是这种竖排表头。

做法：把同一条竖列上的单字按纵坐标拼回一个词，判断它在产物里有没有；没有就补一个
**单元格文字竖排**（`w:textDirection=tbRlV`）的 1×1 表格放到上下文锚点之后——Word 里
渲染出来就是竖排条，观感接近原件，而不是横着塞一行。

只处理**纯中文**且 4–30 字的竖排块：英文论文里 `dir` 非水平的行是公式字形，
按竖排补进去只会制造错位噪声。
"""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..source_cache import active_cache_for

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查
    from ..docx_session import DocxTarget

MIN_CHARS = 4
MAX_CHARS = 30
MAX_GROUPS = 60
ROW_GAP = 4.0
COLUMN_TOLERANCE = 4.0
_CJK = re.compile(r"[\u4e00-\u9fff]")


def restore_vertical_text(document: DocxTarget, source_pdf: Path) -> int:
    """把竖排中文补成 Word 竖排单元格，返回补回的块数。"""
    from ..docx_session import commit_docx, load_docx

    target, owned = load_docx(document)
    try:
        changed = _restore(target, Path(source_pdf))
    finally:
        if owned:
            commit_docx(target, document, owned=owned)
    return changed


def _restore(document: Any, source_pdf: Path) -> int:
    paragraphs = [_plain(paragraph.text) for paragraph in document.paragraphs]
    if not any(paragraphs):
        return 0
    body = "".join(paragraphs)
    inserted = 0
    for groups, lines in _page_candidates(source_pdf):
        for text, top in groups:
            if inserted >= MAX_GROUPS:
                return inserted
            if text in body:
                continue
            anchor = _anchor(document, paragraphs, lines, top)
            if anchor is None:
                continue
            _insert_vertical(document, anchor, text)
            body += text
            inserted += 1
    return inserted


def _page_candidates(
    source_pdf: Path, *, max_pages: int = 2000
) -> list[tuple[list[tuple[str, float]], list[tuple[float, str]]]]:
    """按页取出（竖排候选块, 横排行[y0, 文本尾]）；读盘一次，返回纯 Python 数据。"""
    cache = active_cache_for(source_pdf)
    if cache is not None:
        page_blocks = [
            cache.page_dict(number)["blocks"] for number in range(min(cache.page_count, max_pages))
        ]
    else:
        pymupdf = _pymupdf()
        pdf = pymupdf.open(str(source_pdf))
        try:
            page_blocks = [
                pdf[number].get_text("dict")["blocks"]
                for number in range(min(pdf.page_count, max_pages))
            ]
        finally:
            pdf.close()
    pages: list[tuple[list[tuple[str, float]], list[tuple[float, str]]]] = []
    for blocks in page_blocks:
        columns: dict[int, list[tuple[float, float, str]]] = defaultdict(list)
        lines: list[tuple[float, str]] = []
        for block in blocks:
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                direction = line.get("dir", (1.0, 0.0))
                text = "".join(span.get("text", "") for span in line.get("spans", []))
                if abs(direction[1]) > 0.5:
                    if text.strip() and _CJK.search(text):
                        x0, y0, _, y1 = line["bbox"]
                        columns[round(x0 / COLUMN_TOLERANCE)].append((y0, y1, text.strip()))
                    continue
                needle = _plain(text)[-24:]
                if len(needle) >= 4:
                    lines.append((line["bbox"][1], needle))
        pages.append((_groups(columns), lines))
    return pages


def _groups(columns: dict[int, list[tuple[float, float, str]]]) -> list[tuple[str, float]]:
    groups: list[tuple[str, float]] = []
    for items in columns.values():
        items.sort(key=lambda item: item[0])
        run: list[tuple[float, float, str]] = []
        for item in items:
            if run and item[0] - run[-1][1] > ROW_GAP:
                groups.extend(_finish(run))
                run = []
            run.append(item)
        groups.extend(_finish(run))
    return groups


def _finish(run: list[tuple[float, float, str]]) -> list[tuple[str, float]]:
    text = "".join(item[2] for item in run)
    if not MIN_CHARS <= len(text) <= MAX_CHARS:
        return []
    if len(_CJK.findall(text)) != len(text):
        return []
    return [(text, run[0][0])]


def _anchor(
    document: Any, paragraphs: list[str], lines: list[tuple[float, str]], top: float
) -> Any:
    """锚点：该页纵坐标在竖排块之上、且能对上产物段落的最近一行。"""
    for y0, needle in sorted(lines, key=lambda item: -item[0]):
        if y0 > top:
            continue
        for paragraph, text in zip(document.paragraphs, paragraphs, strict=False):
            if needle and needle in text:
                return paragraph
    return None


def _insert_vertical(document: Any, anchor: Any, text: str) -> None:
    """在锚点段落之后插入 1×1 表格，单元格文字竖排。"""
    from docx.oxml.ns import qn
    from docx.shared import Pt

    table = document.add_table(rows=1, cols=1)
    table.autofit = False
    cell = table.cell(0, 0)
    cell.width = Pt(len(text) * 9 + 6)
    cell.text = text
    properties = cell._tc.get_or_add_tcPr()
    direction = properties.makeelement(qn("w:textDirection"), {})
    direction.set(qn("w:val"), "tbRlV")
    properties.append(direction)
    anchor._p.addnext(table._tbl)


def _plain(text: str) -> str:
    return "".join(char for char in text if char.isalnum())


def _pymupdf():
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    return load_pymupdf()
