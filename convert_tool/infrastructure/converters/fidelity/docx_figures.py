"""DOCX 图片与图注归属修复：浮动图/多图段落按源 PDF 位置回填并绑定图注。

从 ``docx_layout_fidelity`` 拆出；对外仍由该模块门面 re-export。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from ..docx_session import commit_docx, load_docx
from ..source_cache import active_cache_for

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查
    from docx.document import Document as DocumentObject


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _pdf_image_overlap(source: Path) -> tuple[tuple[float, float, float, float], list[str]] | None:
    """取第一页唯一图片的矩形及与其垂直重叠的文本行。"""
    import pymupdf

    cache = active_cache_for(source)
    if cache is not None:
        if cache.page_count == 0:
            return None
        blocks = cache.page_dict(0)["blocks"]
    else:
        document = pymupdf.open(str(source))
        try:
            if not document:
                return None
            blocks = document[0].get_text("dict")["blocks"]
        finally:
            document.close()
    images = [tuple(image["bbox"]) for image in blocks if image["type"] == 1]
    if len(images) != 1:
        return None
    rect = images[0]
    overlapping = [
        "".join(span["text"] for span in line["spans"]).strip()
        for block in blocks
        for line in block.get("lines", [])
        if line["spans"] and not (line["bbox"][3] < rect[1] or line["bbox"][1] > rect[3])
    ]
    overlapping = [text for text in overlapping if text]
    return rect, overlapping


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
