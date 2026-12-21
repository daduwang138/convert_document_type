"""流式页面与 body 级校正：页首对齐、旋转水印剥离、重复段清理、缩进放宽与分节符清理。

从 ``flow_lines`` 拆出；对外仍由该模块门面 re-export。"""

from __future__ import annotations

import re
from typing import Any

from .flow_source import _compact

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


_M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"


_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"


def _section_margins(document) -> dict[Any, tuple[float, float]]:
    """每个正文顶层段落所属节的（左边距, 上边距），单位 pt。

    pdf2docx 的段落缩进是相对节边距的；源 PDF 的 x 是页面绝对坐标。此前固定按
    ``_MARGIN_X`` 扣减，只适合节边距为 7.6pt 的封面型样本，普通 A4 报告
    （节左边距 72pt）会把整段再右移 72pt，行宽溢出并多分出一页。
    """
    from docx.oxml.ns import qn

    body = document.element.body

    def margins_from(sect_pr) -> tuple[float, float]:
        if sect_pr is None:
            return 0.0, 0.0
        pg_mar = sect_pr.find(qn("w:pgMar"))
        if pg_mar is None:
            return 0.0, 0.0
        try:
            left = max(0.0, float(pg_mar.get(qn("w:left")) or 0) / 20.0)
            top = max(0.0, float(pg_mar.get(qn("w:top")) or 0) / 20.0)
        except (TypeError, ValueError):
            return 0.0, 0.0
        return left, top

    result: dict[Any, tuple[float, float]] = {}
    pending: list[Any] = []
    for child in body.iterchildren():
        pending.append(child)
        if child.tag == qn("w:p"):
            sect_pr = child.find(qn("w:pPr") + "/" + qn("w:sectPr"))
            if sect_pr is not None:
                value = margins_from(sect_pr)
                for item in pending:
                    if item.tag == qn("w:p"):
                        result[item] = value
                pending = []
        elif child.tag == qn("w:sectPr"):
            value = margins_from(child)
            for item in pending:
                if item.tag == qn("w:p"):
                    result[item] = value
            pending = []
    if pending:
        final_sect = body.find(qn("w:sectPr"))
        value = margins_from(final_sect)
        for item in pending:
            if item.tag == qn("w:p"):
                result[item] = value
    return result


def _page_has_leading_objects(paragraph) -> bool:
    """当前段落之前（直到分节符）是否已有图片/表格等版面对象。

    页首基线对齐只适合纯文本从页顶开始重建的页面；若页首是图片/表格，
    源 PDF 的首个文本行往往在对象下方，拿它算页顶留白会把题注再往下顶。
    """
    from docx.oxml.ns import qn

    previous = paragraph.getprevious()
    while previous is not None:
        if previous.tag == qn("w:tbl"):
            return True
        if previous.tag == qn("w:p"):
            if previous.find(qn("w:pPr") + "/" + qn("w:sectPr")) is not None:
                return False
            if previous.xpath(".//w:drawing | .//w:pict"):
                spacing = previous.find(qn("w:pPr") + "/" + qn("w:spacing"))
                # 行距为 exact 的图形段高度固定，可继续按空段/固定行高参与页顶
                # 对齐；auto/atLeast 时内联图片会按实际高度撑开，无法用行高估算，
                # 拿它算页顶留白会把后续题注/正文整体顶下去。
                if spacing is None or spacing.get(qn("w:lineRule")) != "exact":
                    return True
        previous = previous.getprevious()
    return False


def _restore_wide_cjk_spaces(body) -> bool:
    """补偿表格纯中文标题里被写成半角的空格宽度。

    pdf2docx 会把源 PDF 的 U+3000（如专利页眉 ``说　明　书``、``权　利　要　求　书``）
    写成普通空格，Word 里空格只有半字宽，标题总宽比源少 14–28pt；表格单元格
    又按右对齐/居中定位，导致页眉标题横向错位。这里不替换字符（直接写 U+3000
    会让 LibreOffice 把每个字导出成独立文本对象，破坏整行匹配），而是按缺额给
    run 增加字间距，保持原有文本对象整行结构。仅处理纯中文夹空格的表格文本。
    """
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    pattern = re.compile(r"^[\u4e00-\u9fff]+(?: +[\u4e00-\u9fff]+)+$")
    changed = False
    for table in body.iter(qn("w:tbl")):
        for text_el in table.iter(qn("w:t")):
            text = text_el.text or ""
            if " " not in text or not pattern.fullmatch(text):
                continue
            run = text_el.getparent()
            if run is None or run.tag != qn("w:r"):
                continue
            rpr = run.find(qn("w:rPr"))
            if rpr is None:
                rpr = OxmlElement("w:rPr")
                run.insert(0, rpr)
            size_el = rpr.find(qn("w:sz"))
            try:
                size_pt = int(size_el.get(qn("w:val")) or 21) / 2.0 if size_el is not None else 10.5
            except ValueError:
                size_pt = 10.5
            spaces = text.count(" ")
            extra_tw = round(spaces * size_pt * 0.5 * 20.0 / max(1, len(text)))
            if extra_tw <= 0:
                continue
            spacing_el = rpr.find(qn("w:spacing"))
            if spacing_el is None:
                spacing_el = OxmlElement("w:spacing")
                anchor = rpr.find(qn("w:sz"))
                if anchor is not None:
                    anchor.addprevious(spacing_el)
                else:
                    rpr.append(spacing_el)
                current = 0
            else:
                try:
                    current = int(spacing_el.get(qn("w:val")) or 0)
                except ValueError:
                    current = 0
            spacing_el.set(qn("w:val"), str(current + extra_tw))
            changed = True
    return changed


def _align_page_top(paragraph, first_line: dict, top_margin: float) -> bool:
    """页首首段：清掉 pdf2docx 的零散前置空段，腾出精确的页顶留白。

    流式转换常用一个或多个空段（带 `w:after`）模拟源页顶留白；空段累计高度和
    LibreOffice 的基线偏移会让整页文字统一上/下偏几磅到十几磅。这里仅当当前
    段落之前直到分节符全是纯空段时生效，用单个 1pt 空段 + 精确 after 复现源行
    基线的页顶位置。
    """
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    ppr = paragraph.find(qn("w:pPr"))
    if ppr is None:
        return False
    spacing = ppr.find(qn("w:spacing"))
    if spacing is None:
        return False
    try:
        line_tw = int(spacing.get(qn("w:line")) or 240)
    except ValueError:
        return False
    gap_tw = round((float(first_line["by"]) - top_margin - 0.8 * (line_tw / 20.0)) * 20.0)

    def empty_height(element) -> int:
        element_ppr = element.find(qn("w:pPr"))
        element_spacing = element_ppr.find(qn("w:spacing")) if element_ppr is not None else None
        if element_spacing is None:
            return 220
        try:
            before = int(element_spacing.get(qn("w:before")) or 0)
            after = int(element_spacing.get(qn("w:after")) or 0)
            line = int(element_spacing.get(qn("w:line")) or 220)
        except ValueError:
            return 220
        height = before + after
        if element_spacing.get(qn("w:lineRule")) == "exact":
            height += line
        else:
            height += 220
        return height

    previous = paragraph.getprevious()
    empties: list[Any] = []
    while previous is not None:
        if previous.tag != qn("w:p"):
            return False
        if previous.find(qn("w:pPr") + "/" + qn("w:sectPr")) is not None:
            break
        if "".join(previous.xpath(".//w:t/text()")).strip():
            return False
        if any(
            element.tag
            in (
                qn("w:br"),
                qn("w:fldChar"),
                qn("w:instrText"),
                qn("w:sym"),
                qn("m:oMath"),
            )
            for element in previous.iter()
        ):
            return False
        empties.append(previous)
        previous = previous.getprevious()
    spacing.set(qn("w:before"), "0")
    if not empties:
        # 节首没有前置空段时，w:before 在分节/分页首段上常被渲染器忽略或折算不一致；
        # 插入一个 1pt 精确行高的占位空段来承载页顶留白。
        if gap_tw > 20:
            filler = OxmlElement("w:p")
            filler_ppr = OxmlElement("w:pPr")
            filler_spacing = OxmlElement("w:spacing")
            filler_spacing.set(qn("w:line"), "20")
            filler_spacing.set(qn("w:lineRule"), "exact")
            filler_spacing.set(qn("w:before"), "0")
            filler_spacing.set(qn("w:after"), str(int(gap_tw - 20)))
            filler_ppr.append(filler_spacing)
            filler.append(filler_ppr)
            paragraph.addprevious(filler)
        return True
    empties.reverse()
    total = sum(empty_height(empty) for empty in empties)
    last = empties[-1]
    last_ppr = last.find(qn("w:pPr"))
    if last_ppr is None:
        last_ppr = OxmlElement("w:pPr")
        last.insert(0, last_ppr)
    last_spacing = last_ppr.find(qn("w:spacing"))
    if last_spacing is None:
        last_spacing = OxmlElement("w:spacing")
        last_ppr.append(last_spacing)
    try:
        last_after = int(last_spacing.get(qn("w:after")) or 0)
        last_before = int(last_spacing.get(qn("w:before")) or 0)
    except ValueError:
        last_after, last_before = 0, 0
    fixed = total - last_after - last_before
    new_after = max(0, int(gap_tw) - fixed)
    last_spacing.set(qn("w:after"), str(new_after))
    last_spacing.set(qn("w:before"), "0")
    return True


def _strip_rotated_margin_text(paragraph, rotated_compacts: set[str]) -> bool:
    """从段落中剥离页边旋转水印文字（含被包进 hyperlink 的情况）。

    pdf2docx 会把侧边竖排水印并进「Abstract」等正文段落，并带着水印跨越
    整页的 bbox 写成几百磅段前距；同时 hyperlink 包裹又让整段无法进入锁行。
    这里先删掉水印字符本身，再按正常源行把剩余正文交给后续锁行逻辑。
    返回段落是否发生变化；整段只剩水印时直接删除该段。
    """
    from docx.oxml.ns import qn

    if not rotated_compacts:
        return False
    text_nodes = [node for node in paragraph.iter(f"{_W}t") if node.text]
    if not text_nodes:
        return False
    compact_chars: list[str] = []
    positions: list[tuple[Any, int]] = []
    for node in text_nodes:
        for index, char in enumerate(node.text):
            if not char.isspace():
                compact_chars.append(char)
                positions.append((node, index))
    compact = "".join(compact_chars)
    hits = [item for item in rotated_compacts if len(item) >= 8 and item in compact]
    if not hits:
        return False
    hit = max(hits, key=len)
    start = compact.find(hit)
    delete: dict[int, set[int]] = {}
    for node, index in positions[start : start + len(hit)]:
        delete.setdefault(id(node), set()).add(index)
    for node in text_nodes:
        indexes = delete.get(id(node))
        if indexes:
            node.text = "".join(
                char for index, char in enumerate(node.text) if index not in indexes
            )
            node.set(_XML_SPACE, "preserve")
    # 去掉只剩水印的空超链接；外层空 run 保留无害，后续 _paragraph_runs 会忽略。
    for link in list(paragraph.xpath(".//w:hyperlink")):
        if not _compact("".join(link.xpath(".//w:t/text()"))):
            parent = link.getparent()
            if parent is not None:
                parent.remove(link)
    # 水印后常跟一个空换行 run（如 <w:r><w:br/></w:r>），若它在剩余正文之前
    # 会多出一空行；删掉首个正文之前、无文字的纯换行 run。
    first_text_run = None
    for child in paragraph:
        if child.tag == f"{_W}r" and _compact("".join(child.xpath(".//w:t/text()"))):
            first_text_run = child
            break
    for child in list(paragraph):
        if child is first_text_run:
            break
        if (
            child.tag == f"{_W}r"
            and child.find(qn("w:br")) is not None
            and not _compact("".join(child.xpath(".//w:t/text()")))
            and not child.xpath(".//w:drawing | .//w:pict")
        ):
            paragraph.remove(child)
    remaining = _compact("".join(paragraph.xpath(".//w:t/text()")))
    if remaining or paragraph.xpath(".//w:drawing | .//w:pict | .//m:oMath | .//w:object"):
        return True
    parent = paragraph.getparent()
    if parent is not None:
        parent.remove(paragraph)
    return True


def _drop_adjacent_duplicate_paragraphs(body) -> int:
    """删除相邻且去空白文本完全相同的重复段落（pdf2docx/text_rescue 重复脚注）。

    只处理长度 ≥30 的纯文本段，避免误删列表标号或空段；遇到图片/表格/分节
    符时断开比较，不跨页合并。
    """
    from docx.oxml.ns import qn

    removed = 0
    previous_text: str | None = None
    for child in list(body.iterchildren()):
        if child.tag != qn("w:p"):
            previous_text = None
            continue
        if child.find(qn("w:pPr") + "/" + qn("w:sectPr")) is not None:
            previous_text = None
            continue
        if child.xpath(".//w:drawing | .//w:pict | .//m:oMath"):
            previous_text = None
            continue
        text = _compact("".join(child.xpath(".//w:t/text()")))
        if not text:
            continue
        if previous_text is not None and len(text) >= 30 and text == previous_text:
            body.remove(child)
            removed += 1
            continue
        previous_text = text
    return removed


def _is_math_heavy_lines(all_lines: list[dict]) -> bool:
    if not all_lines:
        return False
    math_chars = _MATH_CHARS | set("×≤≥∈∑∫∏√∞=")
    math_lines = sum(1 for line in all_lines if any(char in math_chars for char in line["compact"]))
    return math_lines >= max(3, len(all_lines) * 0.30)


def _relax_constrained_indent(paragraph) -> bool:
    """未锁定段落若带 pdf2docx 的巨幅右缩进，会把公式碎片挤成窄列反复折行。

    公式片段常被放成 left/right 双大缩进以近似绝对定位；Word 按此缩进排版
    会把一行碎片折成多行、把整页顶开。仅在右缩进 >75pt 时把右缩进放宽到
    与锁行段一致的负余量（允许行末略微越界），保留左缩进以维持起始位置。
    """
    from docx.oxml.ns import qn

    ppr = paragraph.find(qn("w:pPr"))
    ind = ppr.find(qn("w:ind")) if ppr is not None else None
    if ind is None:
        return False
    try:
        right = int(ind.get(qn("w:right")) or 0)
        left = int(ind.get(qn("w:left")) or 0)
    except (TypeError, ValueError):
        return False
    text = "".join(paragraph.xpath(".//w:t/text()"))
    math_like = any(char in _MATH_CHARS for char in text) or any(
        element.tag in (f"{_M}oMath", f"{_M}oMathPara") for element in paragraph.iter()
    )
    if not math_like:
        return False
    if math_like and left > 1200:
        # 公式段常同时带大左缩进与右缩进/大左缩进+零右缩进：仅把右缩进放宽
        # 到 -2500 twips（约 -125pt），让可用行宽恢复接近整页宽度，公式就不会
        # 被挤成多行把整页顶开。已更宽的不回缩。
        current_right = right
        if current_right > -2500:
            ind.set(qn("w:right"), "-2500")
            return True
        return False
    if right <= 1500:
        return False
    ind.set(qn("w:right"), "-2500")
    return True


def _drop_spurious_section_breaks(body, pages: list[dict], all_lines: list[dict]) -> int:
    """去掉单栏流式输出里 pdf2docx 在公式周边插入的多余分节符。

    pdf2docx 会在页面中途插入 continuous / nextColumn（单栏下等价于强制分页）
    或因公式浮动插入默认 nextPage 空段分节，导致 1 页刻意被拆成 2–3 页。
    对连续/分栏分节直接合并；默认分页分节仅在前后正文映射到同一源页时删除，
    真实跨页分节（前页页码等短文本无法映射）保守保留。
    """
    from docx.oxml.ns import qn

    math_heavy = _is_math_heavy_lines(all_lines)
    if not pages or any(page["lines"] and not page["single_column"] for page in pages):
        return 0
    prefix_pages: dict[str, set[int]] = {}
    suffix_pages: dict[str, set[int]] = {}
    for line in all_lines:
        compact = line["compact"]
        if len(compact) < 12:
            continue
        prefix_pages.setdefault(compact[:20], set()).add(line["page"])
        suffix_pages.setdefault(compact[-20:], set()).add(line["page"])

    def page_of(compact: str) -> int | None:
        if len(compact) < 12:
            return None
        found = prefix_pages.get(compact[:20])
        if found and len(found) == 1:
            return next(iter(found))
        found = suffix_pages.get(compact[-20:])
        if found and len(found) == 1:
            return next(iter(found))
        return None

    def nearest_mapped_page(paragraph, step: str) -> int | None:
        # 公式碎片段文本含上下标/符号，前缀映射可能失败；继续向后/向前扫描到
        # 首个可映射到源页的正文段，但遇到表格或另一处分节符即停，绝不跨页猜。
        current = paragraph
        for _ in range(12):
            current = current.getprevious() if step == "previous" else current.getnext()
            if current is None:
                return None
            if current.tag == qn("w:tbl"):
                return None
            if current.tag != qn("w:p"):
                continue
            if current.find(qn("w:pPr") + "/" + qn("w:sectPr")) is not None:
                return None
            text = _compact("".join(current.xpath(".//w:t/text()")))
            if len(text) < 12:
                continue
            mapped = page_of(text)
            if mapped is not None:
                return mapped
        return None

    removed = 0
    for paragraph in list(body.iterchildren(qn("w:p"))):
        ppr = paragraph.find(qn("w:pPr"))
        sect = ppr.find(qn("w:sectPr")) if ppr is not None else None
        if sect is None:
            continue
        sect_type = sect.find(qn("w:type"))
        value = sect_type.get(qn("w:val")) if sect_type is not None else "nextPage"
        text = _compact("".join(paragraph.xpath(".//w:t/text()")))
        empty = not text and not paragraph.xpath(".//w:drawing | .//w:pict | .//m:oMath")
        drop = False
        if value == "nextColumn":
            drop = True
        elif value == "nextPage" and empty and math_heavy:
            prev_page = nearest_mapped_page(paragraph, "previous")
            next_page = nearest_mapped_page(paragraph, "next")
            drop = prev_page is not None and prev_page == next_page
        if not drop:
            continue
        # 保留分节及其页面属性，只把分节类型降级为连续：直接删 sectPr
        # 会让后续内容继承错误的分节几何（页边距/页面宽度），导致整页行位置偏移。
        if sect_type is None:
            from docx.oxml import OxmlElement

            sect_type = OxmlElement("w:type")
            anchor = sect.find(qn("w:pgSz"))
            if anchor is not None:
                anchor.addprevious(sect_type)
            else:
                sect.append(sect_type)
        sect_type.set(qn("w:val"), "continuous")
        removed += 1

    # pdf2docx 在少数页尾会连写两个 nextPage 分节符（中间只隔空段），
    # 会在 Word 中凭空多出一个空白页；合并为单个分节符。
    previous_break = None
    for child in list(body.iterchildren()):
        if child.tag != qn("w:p"):
            previous_break = None
            continue
        has_sect = child.find(qn("w:pPr") + "/" + qn("w:sectPr")) is not None
        if has_sect:
            text = _compact("".join(child.xpath(".//w:t/text()")))
            empty = not text and not child.xpath(".//w:drawing | .//w:pict | .//m:oMath | .//w:br")
            if empty and previous_break is not None and math_heavy:
                prev_sect = previous_break.find(qn("w:pPr") + "/" + qn("w:sectPr"))
                if prev_sect is not None:
                    prev_type = prev_sect.find(qn("w:type"))
                    if prev_type is None:
                        from docx.oxml import OxmlElement

                        prev_type = OxmlElement("w:type")
                        anchor = prev_sect.find(qn("w:pgSz"))
                        if anchor is not None:
                            anchor.addprevious(prev_type)
                        else:
                            prev_sect.append(prev_type)
                    prev_type.set(qn("w:val"), "continuous")
                    removed += 1
            previous_break = child if empty else None
            continue
        text = _compact("".join(child.xpath(".//w:t/text()")))
        if text or child.xpath(".//w:drawing | .//w:pict | .//m:oMath | .//w:br"):
            previous_break = None
    return removed


_MATH_CHARS = set("∫∑√⟨⟩ϕφψεσ∆Δ→∞≥≤⏞⏟∥∂∼±−˙")
