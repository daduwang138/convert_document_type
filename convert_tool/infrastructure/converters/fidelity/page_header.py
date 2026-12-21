"""把反复出现的页眉/页脚提升为 Word 的页眉/页脚。

为什么需要：PDF 的页眉页脚是**每页各画一遍**的正文文本，pdf2docx 要么每页留一份
（正文里堆一长串「本资料仅供内部交流使用」），要么去重到一份（于是这句话只在文档中间
突兀出现一次，后面几页页眉没了）。两种都不像 Word 文档。业界做法（WPS / Acrobat）
是识别出重复带 → 写成真正的 `w:hdr` / `w:ftr`，Word 自己负责每页显示。

判定口径（宁可不提升，也不要误删正文）：

1. 每页取**首行**与**末行**作为候选，而不是按「顶部 15% 带区」切——正文首行常常就落在
   距页顶 70–100 pt 的位置，按比例切会把正文第一行当成页眉搬走；
2. 同一候选文本（数字归一成 # 后比对）出现在 ≥60% 页面的首行（或末行）才算重复带，
   且至少 3 页；
3. 纯数字（页码）不处理——Word 页码该用域，照文本搬过去重排后会印死一页页码；
4. 正文里同文段落数量必须 ≥2 且 ≤页数+1，否则视为「正文里本来就有这句」，跳过；
5. 只处理单分节文档（多分节是固定版式/表单产物，动页眉会破坏坐标）。
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..source_cache import active_cache_for

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查
    from ..docx_session import DocxTarget

MIN_PAGES = 3
MIN_RATIO = 0.6
MIN_CHARS = 2
_DIGITS = re.compile(r"\d+")
_CONTENT = re.compile(r"[0-9A-Za-z\u4e00-\u9fff]")


def promote_page_headers(document: DocxTarget, source_pdf: Path) -> int:
    """把重复页眉/页脚搬进 Word 页眉页脚区，返回处理的条数。"""
    from ..docx_session import commit_docx, load_docx

    target, owned = load_docx(document)
    try:
        changed = _promote(target, Path(source_pdf))
    finally:
        if owned:
            commit_docx(target, document, owned=owned)
    return changed


def _promote(document: Any, source_pdf: Path) -> int:
    sections = list(document.sections)
    if len(sections) != 1:
        return 0
    pages = _page_edges(source_pdf)
    if len(pages) < MIN_PAGES:
        return 0
    candidates = _repeated_bands(pages)
    if not candidates:
        return 0

    section = sections[0]
    changed = 0
    for text, where in candidates.items():
        paragraphs = [item for item in document.paragraphs if _key(item.text) == text]
        if not 2 <= len(paragraphs) <= len(pages) + 1:
            continue
        style_source = paragraphs[0]
        _write_band(section, where, style_source)
        for paragraph in paragraphs:
            _remove(paragraph)
        changed += 1
    return changed


def _write_band(section: Any, where: str, style_source: Any) -> None:
    """把文本写进页眉/页脚的第一段，字号沿用正文里那份。"""
    from docx.shared import Pt

    container = section.header if where == "top" else section.footer
    paragraph = container.paragraphs[0] if container.paragraphs else container.add_paragraph()
    paragraph.text = style_source.text
    size = next(
        (run.font.size for run in style_source.runs if run.font.size is not None),
        None,
    )
    for run in paragraph.runs:
        if size is not None:
            run.font.size = Pt(size.pt)


def _remove(paragraph: Any) -> None:
    element = paragraph._p
    parent = element.getparent()
    if parent is not None:
        parent.remove(element)


def _page_edges(source_pdf: Path) -> list[tuple[str | None, str | None]]:
    """每页的（首行键, 末行键）。空页给 None。"""
    cache = active_cache_for(source_pdf)
    if cache is not None:
        page_blocks = [cache.page_dict(index)["blocks"] for index in range(cache.page_count)]
    else:
        pymupdf = _pymupdf()
        pdf = pymupdf.open(str(source_pdf))
        try:
            page_blocks = [page.get_text("dict")["blocks"] for page in pdf]
        finally:
            pdf.close()
    result: list[tuple[str | None, str | None]] = []
    for blocks in page_blocks:
        lines: list[tuple[float, float, str]] = []
        for block in blocks:
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                text = "".join(span.get("text", "") for span in line.get("spans", []))
                key = _key(text)
                if len(_CONTENT.findall(key)) < MIN_CHARS:
                    continue
                lines.append((float(line["bbox"][1]), float(line["bbox"][3]), key))
        if not lines:
            result.append((None, None))
            continue
        top = min(lines, key=lambda item: item[0])
        bottom = max(lines, key=lambda item: item[1])
        result.append((top[2], bottom[2]))
    return result


def _repeated_bands(pages: list[tuple[str | None, str | None]]) -> dict[str, str]:
    """统计出现在多少页的首行/末行上，返回 {归一化文本: top|bottom}。"""
    threshold = max(MIN_PAGES, int(len(pages) * MIN_RATIO + 0.5))
    tops = Counter(key for key, _ in pages if key and not _is_number(key))
    bottoms = Counter(key for _, key in pages if key and not _is_number(key))
    repeated: dict[str, str] = {}
    for counter, where in ((tops, "top"), (bottoms, "bottom")):
        for text, count in counter.items():
            if count >= threshold:
                repeated.setdefault(text, where)
    return repeated


def _is_number(key: str) -> bool:
    """除页码占位 # 之外没有实义字符，就是纯页码。"""
    return not _CONTENT.search(key.replace("#", ""))


def _key(text: str) -> str:
    """归一化：只留实义字符、小写、数字归一成 #，用于跨页比对。"""
    return _DIGITS.sub("#", "".join(_CONTENT.findall(text)).lower())


def band_key(text: str) -> str:
    """页眉页脚比对键（评测口径复用同一套归一化，避免两边各算一套）。"""
    return _key(text)


def repeated_band_keys(source_pdf: Path) -> dict[str, str]:
    """源 PDF 里被判定为重复页眉/页脚的文本键 → top|bottom。"""
    pages = _page_edges(Path(source_pdf))
    if len(pages) < MIN_PAGES:
        return {}
    return _repeated_bands(pages)


def _pymupdf():
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    return load_pymupdf()
