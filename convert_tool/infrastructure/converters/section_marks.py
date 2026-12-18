"""压缩 pdf2docx 分节符承载空段落，消除满页后的空白页。

pdf2docx 按源 PDF 页生成「下一页」分节（每页一个 ``w:sectPr``），分节符存放在
一个**空段落**的 ``w:pPr/w:sectPr`` 里。该段落继承 Normal 的字号与段后距，本身
仍占一行高度；当某页正文恰好排满版心时，这个分节段落会被挤到下一页，而分节符
又另起一页，于是多出一张完全空白的页（实测专利样本 16 页源文件在第 9 页后多出
O10 空白页，flow 计页 17）。

处理只针对「空的分节承载段落」：字号压到 1 pt、行距固定 1 pt、段前后距清零，
不移动任何正文/表格/图片，也不改变分节类型与页面尺寸，因此只会减少纵向占用，
不会把内容向下推。非空段落（分节符挂在正文段落上）保持不动。
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import cast

from docx import Document
from docx.oxml.ns import qn
from PIL import Image

# 视觉上为空的位图：三通道都接近白色且基本不透明（pdf2docx 抽出的纯白遮罩/衬底）。
_BLANK_MIN = 245
_BLANK_SPREAD = 10
_ALPHA_MIN = 250

# 1 pt = 20 twips；行距用 exact，避免继承 Normal 的 1.15 倍行距。
_MARK_SIZE = "2"
_MARK_LINE = "20"


def _is_empty_carrier(paragraph) -> bool:
    """段落只承载分节符，没有文字、图片、对象或书签之外的可见内容。"""
    p = paragraph._p
    ppr = p.find(qn("w:pPr"))
    if ppr is None or ppr.find(qn("w:sectPr")) is None:
        return False
    if paragraph.text.strip():
        return False
    # 图片 / OLE / 绘图 / 域代码等可见或可渲染对象一律不动。
    for tag in ("w:drawing", "w:pict", "w:object", "w:fldSimple", "w:instrText"):
        if p.find(f".//{qn(tag)}") is not None:
            return False
    return True


def compact_section_break_paragraphs(docx_path: Path | str) -> int:
    """把空分节段落压到最小高度，返回处理的段落数。"""
    path = Path(docx_path)
    document = Document(str(path))
    changed = 0
    for paragraph in document.paragraphs:
        if not _is_empty_carrier(paragraph):
            continue
        ppr = paragraph._p.pPr
        assert ppr is not None  # _is_empty_carrier 已确认存在 sectPr

        spacing = ppr.find(qn("w:spacing"))
        rpr = ppr.find(qn("w:rPr"))
        size_values = {
            size.get(qn("w:val"))
            for tag in ("w:sz", "w:szCs")
            for size in (rpr.findall(qn(tag)) if rpr is not None else [])
        }
        already_compact = (
            spacing is not None
            and spacing.get(qn("w:before")) == "0"
            and spacing.get(qn("w:after")) == "0"
            and spacing.get(qn("w:line")) == _MARK_LINE
            and spacing.get(qn("w:lineRule")) == "exact"
            and size_values == {_MARK_SIZE}
        )
        if already_compact:
            continue

        if spacing is None:
            spacing = ppr.makeelement(qn("w:spacing"), {})
            # spacing 在 pPr 中有顺序要求，插到 sectPr 之前即可（sectPr 是 pPr 最后子元素）。
            sect_pr = ppr.find(qn("w:sectPr"))
            sect_pr.addprevious(spacing)
        spacing.set(qn("w:before"), "0")
        spacing.set(qn("w:after"), "0")
        spacing.set(qn("w:line"), _MARK_LINE)
        spacing.set(qn("w:lineRule"), "exact")

        rpr = ppr.find(qn("w:rPr"))
        if rpr is None:
            rpr = ppr.makeelement(qn("w:rPr"), {})
            sect_pr = ppr.find(qn("w:sectPr"))
            sect_pr.addprevious(rpr)
        for size_tag in ("w:sz", "w:szCs"):
            size = rpr.find(qn(size_tag))
            if size is None:
                size = rpr.makeelement(qn(size_tag), {})
                rpr.append(size)
            size.set(qn("w:val"), _MARK_SIZE)
        changed += 1

    if changed:
        document.save(str(path))
    return changed


def _blank_image_rids(document) -> set[str]:
    """扫描文档位图，返回视觉上为纯白/全透明衬底的 rId 集合。"""
    cache: dict[str, bool] = {}
    part = document.part

    def is_blank(rid: str) -> bool:
        if rid in cache:
            return cache[rid]
        blank = False
        try:
            blob = part.related_parts[rid].blob
            with Image.open(io.BytesIO(blob)) as image:
                extrema = image.convert("RGBA").getextrema()
            channels = cast(tuple[tuple[int, int], ...], extrema)
            opaque = channels[3][0] >= _ALPHA_MIN
            near_white = all(
                low >= _BLANK_MIN and high - low <= _BLANK_SPREAD for low, high in channels[:3]
            )
            blank = opaque and near_white
        except Exception:  # noqa: BLE001 - 无法解码的图按真实内容保留
            blank = False
        cache[rid] = blank
        return blank

    result: set[str] = set()
    for blip in document.element.iter(qn("a:blip")):
        rid = blip.get(qn("r:embed"))
        if rid and is_blank(rid):
            result.add(rid)
    return result


def _is_blank_image_paragraph(element, blank_rids: set[str]) -> bool:
    """无文字、只含位图且全部为空白衬底图的段落。"""
    if element.tag != qn("w:p"):
        return False
    texts = element.findall(f".//{qn('w:t')}")
    if any((t.text or "").strip() for t in texts):
        return False
    # OLE/矢量对象等不能按空白位图处理。
    for tag in ("w:pict", "w:object"):
        if element.find(f".//{qn(tag)}") is not None:
            return False
    blips = element.findall(f".//{qn('a:blip')}")
    if not blips:
        return False
    return all(blip.get(qn("r:embed")) in blank_rids for blip in blips)


def _is_section_carrier(element) -> bool:
    if element is None or element.tag != qn("w:p"):
        return False
    ppr = element.find(qn("w:pPr"))
    return ppr is not None and ppr.find(qn("w:sectPr")) is not None


def remove_blank_section_spacers(docx_path: Path | str) -> int:
    """删除分节符前导致满页溢出的纯白衬底图段落。

    pdf2docx 会把部分遮罩/衬底（实测为 160×18 全白 PNG）作为行内图放到每页
    末尾，并带较大的段前距；正文恰好满页时，该图连同分节承载段落被挤到下一
    页，形成一张视觉全空的溢出页。仅删除「紧邻分节承载段落、且位图经像素
    校验确为空白」的段落，真实附图/证书/表格截图一律保留。
    """
    path = Path(docx_path)
    document = Document(str(path))
    blank_rids = _blank_image_rids(document)
    if not blank_rids:
        return 0

    body = document.element.body
    removed = 0
    # 从每个分节承载段落向前吃掉连续的空白衬底图段落。
    for carrier in list(body.iter(qn("w:p"))):
        if not _is_section_carrier(carrier):
            continue
        previous = carrier.getprevious()
        while _is_blank_image_paragraph(previous, blank_rids):
            target = previous
            previous = target.getprevious()
            target.getparent().remove(target)
            removed += 1

    if removed:
        document.save(str(path))
    return removed


def normalize_pdf2docx_sections(docx_path: Path | str) -> tuple[int, int]:
    """计页前的分节区整理：压缩空承载段落 + 删除空白衬底溢出图。

    返回 ``(压缩段落数, 删除空白图段落数)``。
    """
    compacted = compact_section_break_paragraphs(docx_path)
    removed = remove_blank_section_spacers(docx_path)
    return compacted, removed
