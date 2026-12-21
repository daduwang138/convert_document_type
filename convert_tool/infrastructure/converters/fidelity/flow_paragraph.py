"""流式段落改写：run 结构探查、OMML 段落对齐、行尾断行与行宽/基线定位。

从 ``flow_lines`` 拆出；对外仍由该模块门面 re-export。"""

from __future__ import annotations

import re
from copy import deepcopy
from statistics import median
from typing import Any

from .flow_source import (
    _compact,
    _filter_existing_spaces,
    _source_gap_offsets,
    _source_gap_positions,
    _source_space_flags,
)

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


_M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"


_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"


_MARGIN_X = 7.6  # 与 pdf_fixed_layout / pdf2docx 一致的水平定位补偿（pt）


_SKIP_TAGS = {
    f"{_W}hyperlink",
    f"{_W}fldSimple",
    f"{_W}fldChar",
    f"{_W}instrText",
    f"{_W}drawing",
    f"{_W}pict",
    f"{_W}object",
    f"{_W}footnoteReference",
    f"{_W}endnoteReference",
    f"{_W}commentReference",
    f"{_W}del",
    f"{_W}ins",
    f"{_W}br",
    f"{_W}sym",
    f"{_M}oMath",
    f"{_M}oMathPara",
}


def _is_toc_entry(paragraph) -> bool:
    """normalize_toc 拆出的目录条目：右对齐点前导制表位。

    这些条目的点线已被去掉，文本变成「标题+页码」，与源 PDF 目录行不再逐字相等；
    若继续参与源行匹配，短标题可能前缀命中后文同名图注/正文并让 cursor 跳到几十页
    之后，导致中间所有正文页失去锁行、页数膨胀。目录条目保留 normalize_toc 的
    成品，跳过锁行匹配，也不推进 cursor。
    """
    ppr = paragraph.find(f"{_W}pPr")
    if ppr is None:
        return False
    tabs = ppr.find(f"{_W}tabs")
    if tabs is None:
        return False
    return any(
        (tab.get(f"{_W}leader") or "").lower() in {"dot", "middleDot"}
        for tab in tabs.findall(f"{_W}tab")
    )


def _paragraph_runs(paragraph, *, allow_breaks: bool = False) -> list[tuple[Any, str]] | None:
    """取出段落的直接文本 run 及文字；复杂结构返回 None 表示跳过。"""
    skip_tags = _SKIP_TAGS - {f"{_W}br"} if allow_breaks else _SKIP_TAGS
    if any(element.tag in skip_tags for element in paragraph.iter()):
        return None
    runs: list[tuple[Any, str]] = []
    for child in paragraph:
        if child.tag == f"{_W}pPr":
            continue
        if child.tag != f"{_W}r":
            return None
        text_parts: list[str] = []
        for sub in child:
            tag = sub.tag
            if tag in (f"{_W}rPr", f"{_W}lastRenderedPageBreak"):
                continue
            if tag == f"{_W}t":
                text_parts.append(sub.text or "")
            elif tag == f"{_W}tab":
                text_parts.append("\t")
            elif tag == f"{_W}br":
                # pdf2docx 有时已在段内写过普通换行；重排会重新按源行插入 w:br。
                # 分页/分栏符不能丢，遇到就跳过整段。
                if sub.get(f"{_W}type") in ("page", "column"):
                    return None
                continue
            else:
                return None
        text = "".join(text_parts)
        if text:
            runs.append((child, text))
    if not runs:
        return None
    return runs


def _has_structure_risk(paragraph, *, allow_breaks: bool = False) -> bool:
    skip_tags = _SKIP_TAGS - {f"{_W}br"} if allow_breaks else _SKIP_TAGS
    return any(element.tag in skip_tags for element in paragraph.iter())


def _visible_text_with_math(paragraph) -> str:
    """按文档顺序拼接正文文本与 OMML 可见文本（m:t），供源行匹配。"""
    return "".join(
        element.text or "" for element in paragraph.iter() if element.tag in (f"{_W}t", f"{_M}t")
    )


def _layout_omml_paragraph(
    paragraph,
    lines: list[dict],
    *,
    previous_line: dict | None,
    previous_line_tw: int | None,
) -> None:
    """只重算 OMML 段落的垂直间距，保留公式 run 不变。"""
    from docx.oxml import OxmlElement

    ppr = paragraph.find(f"{_W}pPr")
    if ppr is None:
        ppr = OxmlElement("w:pPr")
        paragraph.insert(0, ppr)
    spacing = ppr.find(f"{_W}spacing")
    if spacing is None:
        spacing = OxmlElement("w:spacing")
        ppr.append(spacing)
    deltas = [
        lines[index + 1]["by"] - lines[index]["by"]
        for index in range(len(lines) - 1)
        if lines[index + 1]["by"] > lines[index]["by"]
    ]
    line_tw: int | None = None
    if deltas:
        line_tw = int(round(median(deltas) * 20.0))
    else:
        try:
            existing = int(spacing.get(f"{_W}line") or 0)
        except ValueError:
            existing = 0
        max_size = max(line["size"] for line in lines)
        if existing > 0 and spacing.get(f"{_W}lineRule") == "exact":
            # pdf2docx 有时用超大固定行高把公式推到目标 y（例如单页报表公式
            # 行高=155pt），直接保留会把整页内容顶到下一张；超过约 2.5 倍字号
            # 视为定位遗留，改回字号派生的常规行高。
            limit = max(360, int(round(max_size * 20.0 * 2.5)))
            line_tw = existing if existing <= limit else max(120, int(round(max_size * 20.0 * 1.2)))
    if line_tw is not None:
        spacing.set(f"{_W}line", str(max(120, line_tw)))
        spacing.set(f"{_W}lineRule", "exact")
    base_tw = (
        line_tw
        if line_tw is not None
        else max(120, int(round(max(line["size"] for line in lines) * 20.0)))
    )
    before_tw = 0
    first = lines[0]
    if previous_line is not None and previous_line["page"] == first["page"]:
        delta = (first["by"] - previous_line["by"]) * 20.0
        prev_tw = previous_line_tw if previous_line_tw is not None else base_tw
        candidate = int(max(0, round(delta - prev_tw)))
        if candidate / 20.0 <= 160.0:
            before_tw = candidate
    spacing.set(f"{_W}before", str(before_tw))
    spacing.set(f"{_W}after", "0")


def _set_attr(parent, tag: str, values: dict[str, str]):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    element = parent.find(qn(tag))
    if element is None:
        element = OxmlElement(tag)
        parent.append(element)
    for key, value in values.items():
        element.set(qn(key), value)
    return element


def _tab_run(rpr_template):
    """只含一个 ``w:tab`` 的 run，沿用相邻文本 run 的字体属性。"""
    from docx.oxml import OxmlElement

    run = OxmlElement("w:r")
    if rpr_template is not None:
        run.append(deepcopy(rpr_template))
    run.append(OxmlElement("w:tab"))
    return run


def _run_with_text(text: str, tracking: int, rpr_template):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    run = OxmlElement("w:r")
    if rpr_template is not None:
        rpr = deepcopy(rpr_template)
    else:
        rpr = OxmlElement("w:rPr")
    for tag in ("w:spacing", "w:w"):
        old = rpr.find(qn(tag))
        if old is not None:
            rpr.remove(old)
    is_marker = bool(re.fullmatch(r"\[\d{2,4}\]", text))
    if tracking and not is_marker:
        # 段号独立成一个文本行时宽度恒定约 31.7pt；整行补偿会把负字距套到
        # 段号上把它压窄，因此段号自身保持 0 字距，只保留基线抬升。
        spacing = OxmlElement("w:spacing")
        spacing.set(qn("w:val"), str(int(tracking)))
        size = rpr.find(qn("w:sz"))
        if size is not None:
            size.addprevious(spacing)
        else:
            rpr.append(spacing)
    if is_marker:
        # 源 PDF 专利段号用 SimHei 10.5 排版，基线比正文高约 1.3pt；
        # Word 同行混排默认对齐基线，会把段号压低约 1pt。上移半磅单位 3。
        old_position = rpr.find(qn("w:position"))
        if old_position is not None:
            rpr.remove(old_position)
        position = OxmlElement("w:position")
        position.set(qn("w:val"), "2")
        size = rpr.find(qn("w:sz"))
        if size is not None:
            size.addprevious(position)
        else:
            rpr.append(position)
    run.append(rpr)
    text_el = OxmlElement("w:t")
    text_el.text = text
    text_el.set(_XML_SPACE, "preserve")
    run.append(text_el)
    return run


def _drawing_text_line(paragraph, all_lines: list[dict], cursor: int) -> tuple[int, dict] | None:
    """带内嵌图形的文本段：只匹配单行源行，用于修正段落间距/缩进而不改 run。"""
    from docx.oxml.ns import qn

    if not paragraph.xpath("./w:r/w:drawing"):
        return None
    if any(
        paragraph.xpath(f".//w:{tag}")
        for tag in ("oMath", "hyperlink", "fldSimple", "instrText", "footnoteReference", "br")
    ):
        return None
    text = "".join(
        node.text or "" if node.tag == qn("w:t") else "\t"
        for node in paragraph.iter()
        if node.tag in (qn("w:t"), qn("w:tab"))
    )
    compact = _compact(text)
    if len(compact) < 4:
        return None
    for index in range(cursor, len(all_lines)):
        if all_lines[index]["compact"] == compact:
            return index, all_lines[index]
    return None


def _adjust_paragraph_position(
    paragraph,
    line: dict,
    previous_line: dict | None,
) -> int:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    ppr = paragraph.find(qn("w:pPr"))
    if ppr is None:
        ppr = OxmlElement("w:pPr")
        paragraph.insert(0, ppr)
    spacing = ppr.find(qn("w:spacing"))
    if spacing is None:
        spacing = OxmlElement("w:spacing")
        ppr.append(spacing)
    line_tw = max(120, int(round(line["size"] * 20.0)))
    spacing.set(qn("w:line"), str(line_tw))
    spacing.set(qn("w:lineRule"), "exact")
    spacing.set(qn("w:after"), "0")
    if (
        previous_line is not None
        and previous_line["page"] == line["page"]
        and line["by"] > previous_line["by"]
    ):
        delta = (line["by"] - previous_line["by"]) * 20.0
        spacing.set(qn("w:before"), str(int(max(0, round(delta - line_tw)))))
    return line_tw


def _line_segments(runs: list[tuple[Any, str]], start: int, end: int) -> list[tuple[Any, str, Any]]:
    """按原 run 边界切出 [start, end) 的文字，保留每个 run 的 rPr。"""
    from docx.oxml.ns import qn

    segments: list[tuple[Any, str, Any]] = []
    offset = 0
    for run_element, text in runs:
        run_start = offset
        run_end = offset + len(text)
        offset = run_end
        left = max(start, run_start)
        right = min(end, run_end)
        if left >= right:
            continue
        piece = text[left - run_start : right - run_start]
        if piece:
            rpr = run_element.find(qn("w:rPr"))
            segments.append((rpr, piece, run_element))
    return segments


def _wide_space_tracking_delta(line: dict, output_chars: int) -> int:
    """源行全角空格在流式输出转成普通空格/行尾丢失时的字距补偿。

    ``_line_compensation`` 按源 span 文本把 U+3000 计为 1em，但流式重写只
    保留 docx 里的半角空格，且会丢掉行尾空格；结果像发明人 ``吴伟山　张伟龙``
    这类行整行偏窄。按每个全角空格约 0.55em 的差额摊到整行字符上补回，
    显式制表位、空白段不参与。仅在源行确实含 U+3000 时触发。
    """
    spans = line.get("raw", {}).get("spans") or []
    wide_count = sum(str(span.get("text") or "").count("\u3000") for span in spans)
    if wide_count <= 0 or output_chars <= 0:
        return 0
    size = float(line.get("size") or 12.0)
    return int(round(wide_count * size * 0.55 * 20.0 / output_chars))


def _flush_text_buffer(
    paragraph,
    buffer: list[str],
    tracking: int,
    rpr_template,
) -> None:
    """把缓冲文字写成一个 run 并清空缓冲，避免在循环内定义闭包。"""
    if buffer:
        paragraph.append(_run_with_text("".join(buffer), tracking, rpr_template))
        buffer.clear()


def _ensure_source_gap_tab_stops(ppr, stops: list[int]) -> None:
    """为源行水平空档补显式制表位，避免 Word 按默认网格提前落位。

    仅当段落没有既有 ``w:tabs`` 时补，保留 pdf2docx 原有制表位定义不动。
    """
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    valid = sorted({int(pos) for pos in stops if pos > 0})
    if not valid or ppr.find(qn("w:tabs")) is not None:
        return
    tabs = OxmlElement("w:tabs")
    for pos in valid:
        tab = OxmlElement("w:tab")
        tab.set(qn("w:val"), "left")
        tab.set(qn("w:pos"), str(pos))
        tabs.append(tab)
    anchor = None
    for tag in ("w:spacing", "w:ind", "w:jc"):
        anchor = ppr.find(qn(tag))
        if anchor is not None:
            break
    if anchor is not None:
        anchor.addprevious(tabs)
    else:
        ppr.append(tabs)


def _rewrite_paragraph(
    paragraph,
    runs: list[tuple[Any, str]],
    lines: list[dict],
    groups: list[list[dict]],
    line_ranges: list[tuple[int, int]],
    tracking_values: list[int],
    previous_line: dict | None = None,
    previous_line_tw: int | None = None,
    section_left_margin: float = _MARGIN_X,
) -> list[object]:
    """把原段落改写成按源行分组的若干 Word 段落。"""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    original_ppr = paragraph.find(qn("w:pPr"))
    base_ppr = deepcopy(original_ppr) if original_ppr is not None else OxmlElement("w:pPr")
    original_spacing = base_ppr.find(qn("w:spacing"))
    original_line_tw = 408
    if original_spacing is not None and original_spacing.get(qn("w:line")):
        try:
            original_line_tw = max(120, int(original_spacing.get(qn("w:line"))))
        except ValueError:
            pass
    baselines = {id(line): line["by"] for line in lines}
    range_by_id = {id(line): line_ranges[index] for index, line in enumerate(lines)}
    tracking_by_id = {id(line): tracking_values[index] for index, line in enumerate(lines)}

    output: list[object] = []
    previous_group_last = None
    for group_index, group in enumerate(groups):
        if group_index:
            new_p = OxmlElement("w:p")
            new_p.append(deepcopy(base_ppr))
        else:
            new_p = paragraph
            for child in list(new_p):
                new_p.remove(child)
            new_p.append(deepcopy(base_ppr))
        ppr = new_p.find(qn("w:pPr"))
        if ppr is None:
            ppr = OxmlElement("w:pPr")
            new_p.insert(0, ppr)
        spacing = ppr.find(qn("w:spacing"))
        if spacing is None:
            spacing = OxmlElement("w:spacing")
            ppr.append(spacing)
        deltas = [
            group[index + 1]["by"] - group[index]["by"]
            for index in range(len(group) - 1)
            if group[index + 1]["by"] > group[index]["by"]
        ]
        line_tw = (
            int(round(median(deltas) * 20.0))
            if deltas
            else max(original_line_tw, int(group[0]["size"] * 20))
        )
        spacing.set(qn("w:line"), str(max(120, line_tw)))
        spacing.set(qn("w:lineRule"), "exact")
        before_tw: int | None = None
        if previous_group_last is not None:
            delta = (group[0]["by"] - previous_group_last) * 20.0
            candidate = int(max(0, round(delta - line_tw)))
            if candidate / 20.0 <= 160.0 or group[0]["size"] > 16.0:
                before_tw = candidate
        elif (
            previous_line is not None
            and previous_line["page"] == group[0]["page"]
            and group[0]["by"] > previous_line["by"]
        ):
            delta = (group[0]["by"] - previous_line["by"]) * 20.0
            base_tw = previous_line_tw if previous_line_tw is not None else line_tw
            candidate = int(max(0, round(delta - base_tw)))
            # 页底脚注/边注会被分页排到离正文很远的位置；把所有大间距都锁进
            # w:before 会把下一页内容整体顶下去，导致每个源页都溢出一页。
            # 正文级字号下超过约 4 行（160pt）的孤立跳变保留原段落间距。
            if candidate / 20.0 <= 160.0 or group[0]["size"] > 16.0:
                before_tw = candidate
        elif spacing.get(qn("w:before")) is None:
            before_tw = 0
        elif previous_line is None and spacing.get(qn("w:before")) is not None:
            # 段前距是 pdf2docx 按原始行高标定的；锁行后 exact 行高变大时，
            # 固定段前距会把首行基线整体推低（表格后的页首段尤其明显）。
            # 没有前一行可锚定时按行高增量扣回段前距，保持首行基线。
            try:
                old_before = int(spacing.get(qn("w:before")) or 0)
            except ValueError:
                old_before = 0
            adjusted = old_before - max(0, int(round((line_tw - original_line_tw) * 0.78)))
            spacing.set(qn("w:before"), str(max(0, adjusted)))
        if before_tw is not None:
            spacing.set(qn("w:before"), str(before_tw))
        spacing.set(qn("w:after"), "0")

        min_x = min(line["x"] for line in group)
        first_x = group[0]["x"]
        # 允许负缩进：源 PDF 的版心常比 pdf2docx 的节边距更宽（例如 Times/CMR
        # 论文正文 x=66pt、节左边距 72pt），钳到 0 会让整段右移并触发 Word 自动
        # 换行，把一行拆成两行、分页成倍膨胀。直接按「源 x - 节边距」保留负值。
        left_tw = round((min_x - section_left_margin) * 20.0)
        first_tw = max(0, round((first_x - min_x) * 20.0))
        ind = ppr.find(qn("w:ind"))
        if ind is None:
            ind = OxmlElement("w:ind")
            ppr.append(ind)
        ind.set(qn("w:left"), str(int(left_tw)))
        # 右缩进留出负余量，抵消源 PDF 与目标字体宽度度量的舍入差，避免已经按源行
        # 显式断行的长行在行末差 0.5–2 pt 又自动折成两行；中文密排页字体替换偏差
        # 会逐行累计，阈值放宽到约 1.4 em，西文行维持较保守的 0.8 em。
        group_compact = "".join(line.get("compact", "") for line in group)
        cjk_chars = sum(
            1
            for char in group_compact
            if "\u4e00" <= char <= "\u9fff" or "\u3000" <= char <= "\u303f"
        )
        cjk_ratio = cjk_chars / len(group_compact) if group_compact else 0.0
        slack_em = 1.4 if cjk_ratio >= 0.5 else 0.8
        right_slack = max(
            120,
            round(max(line["size"] for line in group) * slack_em * 20.0),
        )
        ind.set(qn("w:right"), str(-int(right_slack)))
        ind.set(qn("w:firstLine"), str(int(first_tw)))
        gap_stops: list[int] = []
        for gap_line in group:
            gap_line_x = float(gap_line.get("x", min_x))
            for gap_x in _source_gap_offsets(gap_line).values():
                gap_stops.append(int(round(left_tw + (gap_x - gap_line_x) * 20.0)))
        _ensure_source_gap_tab_stops(ppr, gap_stops)
        for attr in ("hanging",):
            if ind.get(qn(f"w:{attr}")) is not None:
                del ind.attrib[qn(f"w:{attr}")]
        jc = ppr.find(qn("w:jc"))
        if jc is None:
            jc = OxmlElement("w:jc")
            ppr.append(jc)
        jc.set(qn("w:val"), "left")

        for line_index, line in enumerate(group):
            start, end = range_by_id[id(line)]
            tracking = tracking_by_id[id(line)]
            segments = _line_segments(runs, start, end)
            space_flags = _source_space_flags(line)
            gap_positions = _source_gap_positions(line)
            compact_cursor = 0
            last_was_space = False
            if line_index > 0:
                br_run = OxmlElement("w:r")
                br_run.append(OxmlElement("w:br"))
                new_p.append(br_run)
            for rpr, piece, _template in segments:
                start_cursor = compact_cursor
                piece, compact_cursor = _filter_existing_spaces(piece, space_flags, compact_cursor)
                if not piece:
                    continue
                char_cursor = start_cursor
                text_buf: list[str] = []

                for char in piece:
                    if not char.isspace():
                        if char_cursor in gap_positions:
                            if text_buf and not text_buf[-1].isspace():
                                _flush_text_buffer(new_p, text_buf, tracking, rpr)
                                new_p.append(_tab_run(rpr))
                            elif not text_buf and not last_was_space:
                                new_p.append(_tab_run(rpr))
                        text_buf.append(char)
                        char_cursor += 1
                        last_was_space = False
                    else:
                        text_buf.append(char)
                        last_was_space = True
                _flush_text_buffer(new_p, text_buf, tracking, rpr)
        output.append(new_p)
        previous_group_last = baselines[id(group[-1])]

    # 第一个分组复用原段落元素时，其余分组需插回原位置
    anchor = paragraph
    for extra in output[1:]:
        anchor.addnext(extra)
        anchor = extra
    return output
