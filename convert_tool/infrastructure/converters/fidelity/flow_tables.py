"""流式表格校正：首表计数、等宽表同步、页眉页码归一、伪表格拆散与封面表收缩。

从 ``flow_lines`` 拆出；对外仍由该模块门面 re-export。"""

from __future__ import annotations

import re

from .flow_paragraph import _paragraph_runs
from .flow_source import _compact

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _leading_table_count(body) -> int:
    count = 0
    for child in body.iterchildren():
        if child.tag == f"{_W}p":
            if len(_compact("".join(child.xpath(".//w:t/text()")))) >= 10:
                break
            continue
        if child.tag == f"{_W}tbl":
            count += 1
    return count


def _has_size_merged_tab_paragraph(body, all_lines: list[dict]) -> bool:
    """封面型文档里是否存在「w:tab 拼接且跨越不同字号」的段落。"""
    from docx.oxml.ns import qn

    cursor = 0
    for paragraph in body.iterchildren(qn("w:p")):
        has_inline_tab = any(
            child.tag == qn("w:r") and child.find(qn("w:tab")) is not None for child in paragraph
        )
        if not has_inline_tab:
            continue
        runs = _paragraph_runs(paragraph)
        if runs is None:
            continue
        compact = _compact("".join(text for _, text in runs))
        if len(compact) < 4:
            continue
        for start in range(cursor, len(all_lines)):
            acc = ""
            end = start
            while end < len(all_lines) and len(acc) < len(compact):
                if end > start and all_lines[end]["page"] != all_lines[start]["page"]:
                    break
                acc += all_lines[end]["compact"]
                end += 1
                if len(acc) >= len(compact):
                    break
            if acc == compact and end > start:
                sizes = [line["size"] for line in all_lines[start:end]]
                if len(sizes) >= 2 and max(sizes) - min(sizes) > 0.6:
                    return True
                cursor = end
                break
    return False


def _sync_equal_table_grids(body) -> bool:
    """把 pdf2docx 误写成等宽默认值的表格网格同步回首行单元格宽度。

    pdf2docx 生成封面信息表、专利页眉表时常写出 ``tblGrid`` 每列等宽（如 3 列
    各 3123 twips），而同一行 ``tcW`` 实际是 252/4560/4520。Word/LibreOffice
    按网格排表，结果摘要栏被挤到页面中间、页眉标题和申请号横向漂移。这里只在
    网格本身等宽、首行单元格宽度明显不等时，用首行 tcW/gridSpan 反推每列宽度。
    """
    from docx.oxml.ns import qn

    changed = False
    for table in body.iter(qn("w:tbl")):
        grid = table.find(qn("w:tblGrid"))
        if grid is None:
            continue
        cols = grid.findall(qn("w:gridCol"))
        if len(cols) < 2:
            continue
        try:
            old = [int(col.get(qn("w:w")) or 0) for col in cols]
        except ValueError:
            continue
        if not old or min(old) <= 0:
            continue
        if max(old) - min(old) > max(2, int(sum(old) / len(old) * 0.01)):
            continue
        row = table.find(qn("w:tr"))
        if row is None:
            continue
        widths: list[int] = []
        for cell in row.findall(qn("w:tc")):
            tc_pr = cell.find(qn("w:tcPr"))
            weight = None
            span = 1
            if tc_pr is not None:
                width_el = tc_pr.find(qn("w:tcW"))
                span_el = tc_pr.find(qn("w:gridSpan"))
                if width_el is not None:
                    try:
                        weight = int(width_el.get(qn("w:w")) or 0)
                    except ValueError:
                        weight = None
                if span_el is not None:
                    try:
                        span = max(1, int(span_el.get(qn("w:val")) or 1))
                    except ValueError:
                        span = 1
            if not weight or span < 1 or len(widths) + span > len(cols):
                widths = []
                break
            each = weight // span
            if each <= 0:
                widths = []
                break
            widths.extend([each] * span)
        if len(widths) != len(cols):
            continue
        if max(abs(a - b) for a, b in zip(old, widths, strict=True)) <= max(
            2, int(sum(old) / len(old) * 0.02)
        ):
            continue
        for col, width in zip(cols, widths, strict=True):
            col.set(qn("w:w"), str(width))
        changed = True
    return changed


def _normalize_header_page_numbers(body) -> bool:
    """按源宽度收紧页眉表页码的西文字距（目标字体数字偏宽约 2pt）。"""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    changed = False
    for table in body.iter(qn("w:tbl")):
        table_text = _compact("".join(table.xpath(".//w:t/text()")))
        if not any(marker in table_text for marker in ("说明书", "权利要求书", "附图")):
            continue
        for cell in table.iter(qn("w:tc")):
            text = _compact("".join(cell.xpath(".//w:t/text()")))
            if not re.match(r"^\d+/\d+页$", text):
                continue
            for run in cell.iter(qn("w:r")):
                rpr = run.find(qn("w:rPr"))
                if rpr is None:
                    continue
                spacing = rpr.find(qn("w:spacing"))
                if spacing is None:
                    spacing = OxmlElement("w:spacing")
                    sz = rpr.find(qn("w:sz"))
                    if sz is not None:
                        sz.addprevious(spacing)
                    else:
                        rpr.append(spacing)
                if spacing.get(qn("w:val")) != "-9":
                    spacing.set(qn("w:val"), "-9")
                    changed = True
    return changed


def _unwrap_spurious_label_tables(body, all_lines: list[dict]) -> bool:
    """还原 pdf2docx 误把「段号列 + 正文首行」包成的页眉附表行。

    专利页眉表之后的首段若段号与正文首行被识别成两列表格，单元格宽度会被页眉
    网格压缩，单元格内正文多折 1–2 字符，行高又锁成 exact 只够一行，导致整段
    错位并把后续页内容整体顶下。这里把这种附表中的单元格段落合并回一个顶层
    段落，并拼接紧邻的无段号续行段落，让后续流式锁行统一重建段落缩进与行距。
    """
    from docx.oxml.ns import qn

    label_re = re.compile(r"^\[\d+\]$")
    source_blob = "".join(line["compact"] for line in all_lines)
    changed = False
    for table in list(body.iterchildren(qn("w:tbl"))):
        rows = table.findall(qn("w:tr"))
        if len(rows) < 2:
            continue
        header_text = _compact("".join(rows[0].xpath(".//w:t/text()")))
        if not any(marker in header_text for marker in ("说 明 书", "权利要求书", "CN ", "页")):
            continue
        header_compact = header_text.replace(" ", "")
        if not any(marker in header_compact for marker in ("说明书", "权利要求书", "CN", "页")):
            continue
        trailing = rows[1:]
        if len(trailing) != 1:
            continue
        cells = trailing[0].findall(qn("w:tc"))
        if len(cells) != 2:
            continue
        cell_paragraphs = [p for cell in cells for p in cell.findall(qn("w:p"))]
        if len(cell_paragraphs) != 2:
            continue
        label = _compact("".join(cell_paragraphs[0].xpath(".//w:t/text()")))
        body_text = _compact("".join(cell_paragraphs[1].xpath(".//w:t/text()")))
        if not label_re.match(label) or len(body_text) < 10:
            continue
        merged = cell_paragraphs[0]
        for child in list(cell_paragraphs[1]):
            if child.tag != qn("w:pPr"):
                merged.append(child)
        table.remove(trailing[0])
        merged_parent = merged.getparent()
        if merged_parent is not None:
            merged_parent.remove(merged)
        table.addnext(merged)
        combined = _compact("".join(merged.xpath(".//w:t/text()")))
        # 续行（无段号）常被 pdf2docx 拆成表后独立段落，拼回同一段以便按源行
        # 统一重建首行/续行缩进；只在拼接文本确为源行连续片段时合并。
        while True:
            nxt = merged.getnext()
            if nxt is None or nxt.tag != qn("w:p"):
                break
            if nxt.find(qn("w:pPr") + "/" + qn("w:sectPr")) is not None:
                break
            if nxt.xpath(".//w:drawing | .//w:pict | .//m:oMath"):
                break
            nxt_text = _compact("".join(nxt.xpath(".//w:t/text()")))
            if len(nxt_text) < 4 or re.match(r"^\[\d+\]", nxt_text):
                break
            if combined + nxt_text not in source_blob:
                break
            for child in list(nxt):
                if child.tag != qn("w:pPr"):
                    merged.append(child)
            combined += nxt_text
            nxt.getparent().remove(nxt)
        changed = True
    return changed


def _shrink_cover_tables(body, pages: list[dict]) -> bool:
    """封面表格总高顶满页面时，小幅压缩最后一张表的行高，避免封面溢出成两页。"""
    from docx.oxml.ns import qn

    page_height = pages[0]["height"] if pages else 841.9
    leading_tables = []
    height_sum = 0
    for child in body.iterchildren():
        if child.tag == f"{_W}p":
            text = _compact("".join(child.xpath(".//w:t/text()")))
            if len(text) >= 10:
                break
            continue
        if child.tag != f"{_W}tbl":
            continue
        leading_tables.append(child)
        for height in child.xpath(".//w:trPr/w:trHeight"):
            try:
                height_sum += int(height.get(qn("w:val")) or 0)
            except ValueError:
                continue
    if len(leading_tables) < 3 or height_sum <= page_height * 20 * 0.90:
        return False
    last = leading_tables[-1]
    changed = False
    for height in last.xpath(".//w:trPr/w:trHeight"):
        try:
            value = int(height.get(qn("w:val")) or 0)
        except ValueError:
            continue
        new_value = max(400, value - 1000)
        if new_value != value:
            height.set(qn("w:val"), str(new_value))
            changed = True
    return changed
