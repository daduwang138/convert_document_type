"""流式源行锁定 pass：把源 PDF 的每一行锁进 Word 段落行。

pdf2docx 生成的是「一个段落若干 run」，Word 重新排版时会按自己的字宽/避头尾
规则换行，导致可编辑产物（flow）的每行起点、行宽和分页持续漂移。这里对**单栏、
纯文本、无复杂对象**的页面做保守重排：

1. 按基线合并源 PDF 文本碎片，得到逻辑源行（文本、x、基线、字号、原始 spans）；
2. 对每个纯文本 Word 段落，把段落去空白文本与连续源行严格比对（唯一、同页）；
3. 按字号变化与行距突变把连续源行拆回逻辑段落；
4. 段内用 ``<w:br/>`` 强制在源行尾断行，用行宽补偿 ``w:spacing`` 对齐行宽，
   用基线差重算段前距与 ``exact`` 行距，并按源行 x 重设左右/首行缩进。

只处理能精确对齐的段落；多栏页、含图页、含公式/超链接/域/图片的
段落跳过，保持原样。单栏判定与语言无关：英文/数学单栏论文只要正文行
跨过页面中线即可启用；真双栏/多栏页正文收在各自栏内、跨中线比例接近 0。
"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from statistics import median
from typing import TYPE_CHECKING, Any

from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查
    from docx.document import Document as DocumentObject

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


def _compact(text: str) -> str:
    return "".join(char for char in text if not char.isspace())


def _source_pages(source_pdf: Path) -> list[dict]:
    """返回每页的源行、页面尺寸与是否适合锁行。"""
    pymupdf = load_pymupdf()
    document = pymupdf.open(str(source_pdf))
    pages: list[dict] = []
    try:
        for pno, page in enumerate(document):
            width = float(page.rect.width)
            height = float(page.rect.height)
            chunks: list[tuple[float, float, dict]] = []
            for block in page.get_text("dict").get("blocks", []):
                if block.get("type") == 1:
                    continue
                for line in block.get("lines", []):
                    # 页边竖排/旋转水印（如 arXiv 侧边编号）不是正文流：它的
                    # bbox 跨越整页，按基线排序会插进正文中间；如果被锁定成段落
                    # 前的超大间距，会把整页顶开，导致可分页数成倍膨胀。
                    direction = line.get("dir") or (1.0, 0.0)
                    if abs(float(direction[0])) < 0.9:
                        continue
                    line_spans = [
                        span for span in line.get("spans", []) if str(span.get("text") or "")
                    ]
                    if not line_spans or not _compact(
                        "".join(str(span["text"]) for span in line_spans)
                    ):
                        continue
                    origin_y = float(line_spans[0].get("origin", (0.0, line["bbox"][1]))[1])
                    chunks.append((origin_y, float(line["bbox"][0]), line))
            chunks.sort(key=lambda item: (item[0], item[1]))
            groups: list[list[tuple[float, float, dict]]] = []
            for origin_y, x0, line in chunks:
                if groups and abs(origin_y - groups[-1][0][0]) <= 0.8:
                    groups[-1].append((origin_y, x0, line))
                else:
                    groups.append([(origin_y, x0, line)])
            lines: list[dict] = []
            for items in groups:
                items.sort(key=lambda item: item[1])
                spans: list[dict] = []
                for _, _, line in items:
                    spans.extend(
                        span for span in line.get("spans", []) if str(span.get("text") or "")
                    )
                text = "".join(str(span.get("text") or "") for span in spans)
                compact = _compact(text)
                if not compact:
                    continue
                bbox = [
                    min(float(item[2]["bbox"][0]) for item in items),
                    min(float(item[2]["bbox"][1]) for item in items),
                    max(float(item[2]["bbox"][2]) for item in items),
                    max(float(item[2]["bbox"][3]) for item in items),
                ]
                baseline = float(spans[0].get("origin", (0.0, bbox[1]))[1])
                size = max(float(span.get("size") or 10.0) for span in spans)
                raw = {
                    "spans": spans,
                    "bbox": bbox,
                    "wmode": items[0][2].get("wmode", 0),
                }
                lines.append(
                    {
                        "page": pno,
                        "page_index": len(lines),
                        "raw": raw,
                        "text": text,
                        "compact": compact,
                        "x": bbox[0],
                        "y": bbox[1],
                        "by": baseline,
                        "size": size,
                    }
                )
            # 单栏判定：正文行应大面积跨过页面中线。
            # 此前用「右半页起笔比例 ≤ 20%」来判断，会把单栏数学/英文论文误判为
            # 多栏——居中公式、缩进标题和短表格行都会从右半页起笔；同时多栏页
            # 的左右栏文本几乎不会跨过中线。这里改用跨中线比例：真双栏/多栏正文
            # 都收在各自栏内，跨中线比例接近 0；单栏正文即使夹公式也仍有大量行
            # 横跨中线。用合并前的原始行块判定，不能用按基线合并后的 lines——
            # 多栏页同一基线的左右栏会被并成一条长行，从而被误判成单栏。
            body_chunks: list[tuple[float, float]] = []
            for _origin_y, chunk_x, chunk_line in chunks:
                chunk_text = "".join(
                    str(span.get("text") or "") for span in chunk_line.get("spans", [])
                )
                compact_chunk = _compact(chunk_text)
                if len(compact_chunk) < 6:
                    continue
                y0 = float(chunk_line["bbox"][1])
                y1 = float(chunk_line["bbox"][3])
                if 0.06 * height <= (y0 + y1) / 2 <= 0.94 * height:
                    body_chunks.append((chunk_x, float(chunk_line["bbox"][2])))
            crossing = sum(1 for x0, x1 in body_chunks if x0 < width * 0.5 < x1)
            crossing_ratio = crossing / len(body_chunks) if body_chunks else 0.0
            single_column = not body_chunks or crossing_ratio >= 0.30
            pages.append(
                {
                    "page": pno,
                    "width": width,
                    "height": height,
                    "lines": lines,
                    # 语言不再作为门槛：单栏英文/数学论文同样需要源行锁定；中文
                    # 多栏报纸仍由跨中线比例挡在外面。
                    "single_column": single_column,
                }
            )
    finally:
        document.close()
    return pages


def _group_lines(lines: list[dict]) -> list[list[dict]]:
    """把连续源行拆回逻辑段落：字号变化或基线间距突变处切分。"""
    if not lines:
        return []
    deltas = [
        lines[index + 1]["by"] - lines[index]["by"]
        for index in range(len(lines) - 1)
        if lines[index + 1]["by"] > lines[index]["by"]
    ]
    typical = median(deltas) if deltas else max(lines[0]["size"] * 1.4, 10.0)
    groups: list[list[dict]] = [[lines[0]]]
    for previous, current in zip(lines, lines[1:], strict=False):
        gap = current["by"] - previous["by"]
        # 居中多行标题/副标题：每行起点不同但水平中心对齐，必须各自成段才能
        # 分别复现各自的 x；若并成一个左对齐段，第二行会被拉回第一行起点。
        center_previous = (previous["x"] + float(previous["raw"]["bbox"][2])) / 2.0
        center_current = (current["x"] + float(current["raw"]["bbox"][2])) / 2.0
        centered_pair = (
            abs(center_current - center_previous) <= 1.5 and abs(current["x"] - previous["x"]) > 2.0
        )
        if (
            abs(current["size"] - previous["size"]) > 0.6
            or gap <= 0
            or gap > typical * 1.55
            or centered_pair
        ):
            groups.append([current])
        else:
            groups[-1].append(current)
    return groups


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
    if tracking:
        spacing = OxmlElement("w:spacing")
        spacing.set(qn("w:val"), str(int(tracking)))
        size = rpr.find(qn("w:sz"))
        if size is not None:
            size.addprevious(spacing)
        else:
            rpr.append(spacing)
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
        # 右缩进留出约 0.8 em 的负余量，抵消源 PDF 与目标字体宽度度量的舍入差，
        # 避免已经按源行显式断行的长行在行末差 0.5–2 pt 又自动折成两行。
        right_slack = max(120, round(max(line["size"] for line in group) * 0.8 * 20.0))
        ind.set(qn("w:right"), str(-int(right_slack)))
        ind.set(qn("w:firstLine"), str(int(first_tw)))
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
            if line_index > 0:
                br_run = OxmlElement("w:r")
                br_run.append(OxmlElement("w:br"))
                new_p.append(br_run)
            for rpr, piece, _template in segments:
                new_p.append(_run_with_text(piece, tracking, rpr))
        output.append(new_p)
        previous_group_last = baselines[id(group[-1])]

    # 第一个分组复用原段落元素时，其余分组需插回原位置
    anchor = paragraph
    for extra in output[1:]:
        anchor.addnext(extra)
        anchor = extra
    return output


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


def restore_flow_lines(docx_path: Path | DocumentObject, source_pdf: Path) -> int:
    """按源 PDF 行锁住流式 DOCX 的段落换行与缩进，返回改写的段落数。"""
    from docx.oxml.ns import qn

    from ..docx_session import commit_docx, load_docx
    from ..pdf_fixed_layout import _line_compensation

    pages = _source_pages(Path(source_pdf))
    all_lines: list[dict] = []
    for page in pages:
        if page["single_column"]:
            all_lines.extend(page["lines"])
    if not all_lines:
        return 0

    document, owned = load_docx(docx_path)
    body = document.element.body
    # 封面型（≥3 张前置表 + tab 拼接跨字号段落）沿用原有严格路径；其余单栏中文
    # 页面启用通用路径（允许处理 pdf2docx 已写出的普通换行，并在页首对齐基线）。
    cover_gate = _leading_table_count(body) >= 3 and _has_size_merged_tab_paragraph(body, all_lines)
    allow_breaks = not cover_gate
    cursor = 0
    changed = 0
    section_left = _section_margins(document)
    previous_line: dict | None = None
    previous_line_tw: int | None = None
    for paragraph in list(body.iterchildren()):
        if paragraph.tag != qn("w:p") or paragraph.getparent() is not body:
            previous_line = None
            previous_line_tw = None
            continue
        runs = _paragraph_runs(paragraph, allow_breaks=allow_breaks)
        if runs is None:
            drawing_match = _drawing_text_line(paragraph, all_lines, cursor)
            if drawing_match is not None:
                line_index, line = drawing_match
                prev_tw = _adjust_paragraph_position(paragraph, line, previous_line)
                previous_line = line
                previous_line_tw = prev_tw
                cursor = line_index + 1
                changed += 1
                continue
            previous_line = None
            previous_line_tw = None
            continue
        if not cover_gate and len(paragraph.xpath(".//w:tab")) >= 4 and "\n" not in paragraph.text:
            # 单行多列表格段用多枚 w:tab 定位各列；流式重写会丢掉 tab 停靠位，
            # 导致长行自动折成多行、把整页顶开。含换行的正文段/段首 1–2 个
            # 缩进 tab 仍正常参与锁行。
            previous_line = None
            previous_line_tw = None
            continue
        full_text = "".join(text for _, text in runs)
        compact = _compact(full_text)
        if len(compact) < 4:
            previous_line = None
            previous_line_tw = None
            continue
        if _has_structure_risk(paragraph, allow_breaks=allow_breaks):
            previous_line = None
            previous_line_tw = None
            continue
        # 在源行序列中寻找连续、唯一、同页的匹配
        found: tuple[int, int] | None = None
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
                found = (start, end)
                break
            if len(acc) > len(compact) and not compact.startswith(acc[: len(compact)]):
                continue
        if found is None:
            previous_line = None
            previous_line_tw = None
            continue
        start, end = found
        lines = all_lines[start:end]

        # 原 run 字符区间与源行字符区间一一对应
        char_positions: list[int] = []
        offset = 0
        for _, text in runs:
            for char in text:
                if not char.isspace():
                    char_positions.append(offset)
                offset += 1
        if len(char_positions) != len(compact):
            previous_line = None
            previous_line_tw = None
            continue
        line_ranges: list[tuple[int, int]] = []
        position = 0
        valid = True
        tracking_values: list[int] = []
        for line in lines:
            length = len(line["compact"])
            if position + length > len(char_positions):
                valid = False
                break
            begin = char_positions[position]
            finish = char_positions[position + length - 1] + 1
            line_ranges.append((begin, finish))
            tracking, _ = _line_compensation(line["raw"])
            tracking_values.append(int(tracking))
            position += length
        if not valid:
            previous_line = None
            previous_line_tw = None
            continue

        # 页面首个文本段若前面夹着空段（pdf2docx 为页顶留白生成），会顶下整页文字；
        # 纯文本页首且贴近页顶时清掉紧邻空段，再由 _align_page_top 按源首行
        # 基线精确重建页顶留白。页首有图片/表格时不能这样做。
        first = lines[0]
        page_info = pages[first["page"]]
        leading_objects = _page_has_leading_objects(paragraph)
        if (
            first["page_index"] == 0
            and not leading_objects
            and first["y"] < page_info["height"] * 0.18
        ):
            own_ppr = paragraph.find(qn("w:pPr"))
            own_spacing = own_ppr.find(qn("w:spacing")) if own_ppr is not None else None
            try:
                own_before = (
                    int(own_spacing.get(qn("w:before")) or 0) if own_spacing is not None else 0
                )
            except ValueError:
                own_before = 0
            if own_before > 40:
                previous = None
            else:
                previous = paragraph.getprevious()
            scanned = 0
            while previous is not None and previous.tag == qn("w:p") and scanned < 8:
                scanned += 1
                if previous.xpath("./w:pPr/w:sectPr"):
                    break
                prev_text = "".join(previous.xpath(".//w:t/text()")).strip()
                if prev_text:
                    break
                if any(
                    element.tag in (qn("w:drawing"), qn("w:pict")) for element in previous.iter()
                ):
                    # 保留图形元素所在段落，继续越过它清理纯空段
                    previous = previous.getprevious()
                    continue
                to_remove = previous
                previous = previous.getprevious()
                body.remove(to_remove)

        groups = _group_lines(lines)
        left_margin, top_margin = section_left.get(paragraph, (0.0, 0.0))
        _rewrite_paragraph(
            paragraph,
            runs,
            lines,
            groups,
            line_ranges,
            tracking_values,
            previous_line=previous_line,
            previous_line_tw=previous_line_tw,
            section_left_margin=left_margin,
        )
        if not cover_gate and first["page_index"] == 0 and not leading_objects:
            _align_page_top(paragraph, first, top_margin)
        previous_line = lines[-1]
        previous_line_tw = None
        cursor = end
        changed += 1

    if changed:
        _shrink_cover_tables(body, pages)
        commit_docx(document, docx_path, owned=owned)
    return changed
