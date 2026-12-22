"""把票据几何布局写成 Word：OOXML 表格、绝对定位文字与浮锚图片。"""

from __future__ import annotations

import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast
from xml.sax.saxutils import escape

from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

from .form_layout_geometry import _covers, _group_lines
from .form_layout_types import (
    _A,
    _HEADER_COLUMNS,
    _MARGIN_LEFT,
    _MARGIN_TOP,
    _RENDER_ZOOM,
    _TAB_GAP_PT,
    _W,
    _WP,
    _XML_SPACE,
    EMU_PER_PT,
    TWIPS_PER_PT,
    Cell,
    PageLayout,
    Rect,
    Rule,
    TextRun,
)
from .xml_text import xml_safe


def _hex_color(color: int) -> str:
    return f"{color & 0xFFFFFF:06X}"


def _rule_hex(rule: Rule) -> str:
    return "".join(f"{max(0, min(255, round(channel * 255))):02X}" for channel in rule.color)


def _border_size(rule: Rule) -> int:
    # Word 的边框宽度以 1/8 磅为单位；太细的线至少给 2（0.25 磅），否则看不见。
    return max(2, min(24, round(rule.width * 8)))


def _pick_rule(rules: list[Rule], pos: float, lo: float, hi: float) -> Rule | None:
    best: Rule | None = None
    for rule in rules:
        if abs(rule.pos - pos) > 1.5 or not _covers(rule, lo, hi):
            continue
        if best is None or rule.width > best.width:
            best = rule
    return best


def _sub(el, tag: str, **attrs: str):
    child = el.makeelement(f"{_W}{tag}", {})
    for key, value in attrs.items():
        child.set(f"{_W}{key}", value)
    el.append(child)
    return child


def _text_node(parent, text: str):
    text = xml_safe(text)
    node = parent.makeelement(f"{_W}t", {})
    if text != text.strip() or "  " in text:
        node.set(_XML_SPACE, "preserve")
    node.text = text
    parent.append(node)
    return node


def _run_xml(run: TextRun) -> object:
    """构造一个 w:r，字体/字号/颜色照抄 PDF。"""
    from docx.oxml import OxmlElement

    node = OxmlElement("w:r")
    rpr = _sub(node, "rPr")
    fonts = _sub(rpr, "rFonts")
    for attr in ("ascii", "hAnsi", "eastAsia", "cs"):
        fonts.set(f"{_W}{attr}", run.font)
    if run.bold:
        _sub(rpr, "b")
    _sub(rpr, "color", val=_hex_color(run.color))
    size = max(2, round(run.size * 2))
    _sub(rpr, "sz", val=str(size))
    _sub(rpr, "szCs", val=str(size))
    _text_node(node, run.text)
    return node


def _space_run(size: float) -> object:
    from docx.oxml import OxmlElement

    node = OxmlElement("w:r")
    rpr = _sub(node, "rPr")
    _sub(rpr, "sz", val=str(max(2, round(size * 2))))
    _sub(rpr, "szCs", val=str(max(2, round(size * 2))))
    _text_node(node, " ")
    return node


def _paragraph_xml(
    runs: list[TextRun],
    *,
    indent_pt: float,
    before_pt: float,
    line_pt: float,
    tabs: list[float] | None = None,
    align_right: bool = False,
    align_center: bool = False,
) -> object:
    """构造一个 w:p：缩进 + 段前距负责把文字放到 PDF 里的位置。"""
    from docx.oxml import OxmlElement

    paragraph = OxmlElement("w:p")
    ppr = _sub(paragraph, "pPr")
    if tabs:
        tab_node = _sub(ppr, "tabs")
        for position in tabs:
            _sub(tab_node, "tab", val="left", pos=str(int(position * TWIPS_PER_PT)))
    _sub(
        ppr,
        "spacing",
        before=str(max(0, int(before_pt * TWIPS_PER_PT))),
        line=str(max(20, int(line_pt * TWIPS_PER_PT))),
        lineRule="exact",
    )
    if not align_right and (indent_pt > 0.5 or align_center):
        _sub(ppr, "ind", left=str(int(max(0.0, indent_pt) * TWIPS_PER_PT)))
    if align_right:
        _sub(ppr, "jc", val="right")
    elif align_center:
        _sub(ppr, "jc", val="center")

    ordered = sorted(runs, key=lambda item: item.x0)
    for index, run in enumerate(ordered):
        if index:
            gap = run.x0 - ordered[index - 1].x1
            if gap > _TAB_GAP_PT:
                paragraph.append(OxmlElement("w:tab"))
            elif gap > 1.2:
                paragraph.append(_space_run(max(run.size, ordered[index - 1].size)))
        paragraph.append(_run_xml(run))
    return paragraph


def _cell_paragraphs(cell: Cell) -> list[object]:
    """把一个单元格里的文本按行分组，生成带定位信息的段落。"""
    if not cell.runs:
        return []
    if cell.vertical:
        run = cell.runs[0]
        # 竖排单元格里文字沿 y 方向排：缩进对应「距单元格上边」，段前距对应「距右边」。
        return [
            _paragraph_xml(
                [run],
                indent_pt=max(0.0, run.y0 - cell.y0),
                before_pt=max(0.0, cell.x1 - run.x1),
                line_pt=max(run.size * 1.1, 8.0),
            )
        ]

    paragraphs: list[object] = []
    cursor = cell.y0
    for line in _group_lines(cell.runs):
        line.sort(key=lambda item: item.x0)
        first = line[0]
        size = max(item.size for item in line)
        line_height = max(size * 1.18, 6.0)
        tabs: list[float] = []
        for index in range(1, len(line)):
            if line[index].x0 - line[index - 1].x1 > _TAB_GAP_PT:
                tabs.append(max(0.0, line[index].x0 - cell.x0))
        paragraphs.append(
            _paragraph_xml(
                line,
                indent_pt=max(0.0, first.x0 - cell.x0),
                before_pt=max(0.0, first.y0 - cursor - 0.25 * size),
                line_pt=line_height,
                tabs=tabs,
            )
        )
        cursor = max(cursor, first.y0 + line_height)
    return paragraphs


def _cell_xml(cell: Cell, column_span: int, horizontal: list[Rule], vertical: list[Rule]) -> object:
    from docx.oxml import OxmlElement

    tc = OxmlElement("w:tc")
    tcpr = _sub(tc, "tcPr")
    _sub(tcpr, "tcW", w=str(max(1, int((cell.x1 - cell.x0) * TWIPS_PER_PT))), type="dxa")
    if column_span > 1:
        _sub(tcpr, "gridSpan", val=str(column_span))

    borders = (
        ("top", _pick_rule(horizontal, cell.y0, cell.x0, cell.x1)),
        ("left", _pick_rule(vertical, cell.x0, cell.y0, cell.y1)),
        ("bottom", _pick_rule(horizontal, cell.y1, cell.x0, cell.x1)),
        ("right", _pick_rule(vertical, cell.x1, cell.y0, cell.y1)),
    )
    present = [(name, rule) for name, rule in borders if rule is not None]
    if present:
        node = _sub(tcpr, "tcBorders")
        for name, rule in present:
            _sub(
                node,
                name,
                val=rule.style,
                sz=str(_border_size(rule)),
                space="0",
                color=_rule_hex(rule),
            )

    if cell.vertical:
        _sub(tcpr, "textDirection", val="tbRlV")
    _sub(tcpr, "vAlign", val="top")

    paragraphs = _cell_paragraphs(cell)
    if not paragraphs:
        tc.append(OxmlElement("w:p"))
    for paragraph in paragraphs:
        tc.append(paragraph)
    return tc


def _merge_empty_cells(cells: list[Cell], vertical: list[Rule]) -> list[Cell]:
    """把行内相邻的空单元格并成一格（只在没有竖线的边界上）。

    发票的「合计」行中间是空的；保留一排空单元格既无视觉意义，也会让下游
    「相邻重复单元格」检查误判成合并单元格展开。有竖线的边界不能并，否则会
    丢掉真实的分栏线。
    """
    result: list[Cell] = []
    for cell in cells:
        if result and not cell.runs and not result[-1].runs:
            previous = result[-1]
            if _pick_rule(vertical, cell.x0, previous.y0, previous.y1) is None:
                result[-1] = Cell(previous.x0, cell.x1, previous.y0, previous.y1)
                continue
        result.append(cell)
    return result


def _build_table(document, layout: PageLayout):
    """把 PageLayout 写成一张 Word 表格。

    网格边界必须保留**每一个**单元格边界（哪怕只差 0.1pt）：单元格靠边界值
    索引到网格列，提前合并近似值会让某个单元格找不到自己的列。
    """
    xs = sorted(
        {cell.x0 for row in layout.rows for cell in row.cells}
        | {cell.x1 for row in layout.rows for cell in row.cells}
    )
    table = document.add_table(rows=0, cols=len(xs) - 1)
    tbl = table._tbl
    tblpr = tbl.tblPr
    for child in list(tblpr):
        tblpr.remove(child)
    _sub(
        tblpr,
        "tblW",
        w=str(int((layout.region.x1 - layout.region.x0) * TWIPS_PER_PT)),
        type="dxa",
    )
    _sub(
        tblpr,
        "tblInd",
        w=str(max(0, int((layout.region.x0 - _MARGIN_LEFT) * TWIPS_PER_PT))),
        type="dxa",
    )
    borders = _sub(tblpr, "tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        _sub(borders, edge, val="none", sz="0", space="0", color="000000")
    _sub(tblpr, "tblLayout", type="fixed")
    margins = _sub(tblpr, "tblCellMar")
    for edge in ("top", "left", "bottom", "right"):
        _sub(margins, edge, w="0", type="dxa")

    grid = tbl.find(f"{_W}tblGrid")
    if grid is not None:
        for child in list(grid):
            grid.remove(child)
        for index in range(len(xs) - 1):
            _sub(grid, "gridCol", w=str(max(1, int((xs[index + 1] - xs[index]) * TWIPS_PER_PT))))

    for row in layout.rows:
        tr = tbl.makeelement(f"{_W}tr", {})
        trpr = _sub(tr, "trPr")
        _sub(
            trpr,
            "trHeight",
            val=str(max(1, int((row.y1 - row.y0) * TWIPS_PER_PT))),
            hRule="exact",
        )
        for cell in _merge_empty_cells(row.cells, layout.vertical):
            span = xs.index(cell.x1) - xs.index(cell.x0)
            tr.append(_cell_xml(cell, span, layout.horizontal, layout.vertical))
        tbl.append(tr)
    return table


def _add_spacer(document, height_pt: float) -> None:
    """插入一个极小的空段落，用来把后续内容推到指定 y。"""
    from docx.oxml import OxmlElement

    paragraph = document.add_paragraph()
    ppr = paragraph._p.get_or_add_pPr()
    _sub(
        ppr,
        "spacing",
        before=str(max(0, int(height_pt * TWIPS_PER_PT))),
        line="20",
        lineRule="exact",
    )
    run = OxmlElement("w:r")
    rpr = _sub(run, "rPr")
    _sub(rpr, "sz", val="2")
    _sub(rpr, "szCs", val="2")
    paragraph._p.append(run)


def _add_anchor(document, paragraph, image_path: Path, rect: Rect, behind: bool) -> None:
    """把图片按页面绝对坐标浮动锚定。"""
    from docx.oxml import OxmlElement
    from docx.shared import Pt

    run = paragraph.add_run()
    run.add_picture(str(image_path), width=Pt(rect.width), height=Pt(rect.height))
    drawing = run._r.find(f"{_W}drawing")
    if drawing is None:  # pragma: no cover - 防御
        return
    inline = drawing.find(f"{_WP}inline")
    if inline is None:  # pragma: no cover - 防御
        return
    anchor = OxmlElement("wp:anchor")
    for key, value in (
        ("distT", "0"),
        ("distB", "0"),
        ("distL", "0"),
        ("distR", "0"),
        ("simplePos", "0"),
        ("relativeHeight", str(251658240 + len(document.element.body.findall(f".//{_W}drawing")))),
        ("behindDoc", "1" if behind else "0"),
        ("locked", "0"),
        ("layoutInCell", "1"),
        ("allowOverlap", "1"),
    ):
        anchor.set(key, value)
    simple = OxmlElement("wp:simplePos")
    simple.set("x", "0")
    simple.set("y", "0")
    anchor.append(simple)
    for tag, position in (("wp:positionH", rect.x0), ("wp:positionV", rect.y0)):
        node = OxmlElement(tag)
        node.set("relativeFrom", "page")
        offset = OxmlElement("wp:posOffset")
        offset.text = str(int(position * EMU_PER_PT))
        node.append(offset)
        anchor.append(node)

    for tag in ("extent", "effectExtent"):
        child = inline.find(f"{_WP}{tag}")
        if child is not None:
            anchor.append(child)
    anchor.append(OxmlElement("wp:wrapNone"))
    for tag in ("docPr", "cNvGraphicFramePr"):
        child = inline.find(f"{_WP}{tag}")
        if child is not None:
            anchor.append(child)
    graphic = inline.find(f"{_A}graphic")
    if graphic is not None:
        anchor.append(graphic)
    drawing.remove(inline)
    drawing.append(anchor)


def _add_vertical_textbox(paragraph, run: TextRun, shape_id: int) -> None:
    """竖排文字（发票右侧「下载次数」）用旋转 90° 的文本框放置。"""
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls

    width = max(run.x1 - run.x0, run.size)
    height = max(run.y1 - run.y0, run.size)
    center_x = (run.x0 + run.x1) / 2
    center_y = (run.y0 + run.y1) / 2
    box_width, box_height = height, width
    offset_x = center_x - box_width / 2
    offset_y = center_y - box_height / 2
    size = max(2, round(run.size * 2))
    text = escape(run.text)
    xml = (
        f"<w:r {nsdecls('w', 'wp', 'a')} "
        'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">'
        "<w:drawing>"
        '<wp:anchor distT="0" distB="0" distL="0" distR="0" simplePos="0" '
        'relativeHeight="251662336" behindDoc="0" locked="0" layoutInCell="1" allowOverlap="1">'
        '<wp:simplePos x="0" y="0"/>'
        f'<wp:positionH relativeFrom="page"><wp:posOffset>'
        f"{int(offset_x * EMU_PER_PT)}</wp:posOffset></wp:positionH>"
        f'<wp:positionV relativeFrom="page"><wp:posOffset>'
        f"{int(offset_y * EMU_PER_PT)}</wp:posOffset></wp:positionV>"
        f'<wp:extent cx="{int(box_width * EMU_PER_PT)}" cy="{int(box_height * EMU_PER_PT)}"/>'
        '<wp:effectExtent l="0" t="0" r="0" b="0"/><wp:wrapNone/>'
        f'<wp:docPr id="{shape_id}" name="TextBox {shape_id}"/>'
        "<wp:cNvGraphicFramePr/>"
        "<a:graphic>"
        '<a:graphicData uri="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">'
        f'<wps:wsp><wps:cNvPr id="{shape_id}" name="TextBox {shape_id}"/><wps:cNvSpPr txBox="1"/>'
        "<wps:spPr>"
        f'<a:xfrm rot="5400000"><a:off x="0" y="0"/>'
        f'<a:ext cx="{int(box_width * EMU_PER_PT)}" cy="{int(box_height * EMU_PER_PT)}"/></a:xfrm>'
        '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:noFill/>'
        '<a:ln w="0"><a:noFill/></a:ln></wps:spPr>'
        "<wps:txbx><w:txbxContent><w:p><w:pPr>"
        '<w:spacing w:before="0" w:line="240" w:lineRule="auto"/>'
        "</w:pPr>"
        f'<w:r><w:rPr><w:rFonts w:ascii="{run.font}" w:hAnsi="{run.font}" '
        f'w:eastAsia="{run.font}" w:cs="{run.font}"/>'
        f'<w:color w:val="{_hex_color(run.color)}"/>'
        f'<w:sz w:val="{size}"/><w:szCs w:val="{size}"/></w:rPr>'
        f'<w:t xml:space="preserve">{text}</w:t></w:r></w:p></w:txbxContent></wps:txbx>'
        '<wps:bodyPr rot="0" vert="horz" wrap="none" lIns="0" tIns="0" rIns="0" bIns="0" '
        'anchor="t" anchorCtr="0"><a:noAutofit/></wps:bodyPr>'
        "</wps:wsp></a:graphicData></a:graphic></wp:anchor></w:drawing></w:r>"
    )
    paragraph._p.append(parse_xml(xml))


def _render_images(page, layout: PageLayout, folder: Path) -> list[tuple[Path, Rect, bool]]:
    """把需要保留的图片/矢量图形渲染成 PNG。"""
    pymupdf = load_pymupdf()
    rendered: list[tuple[Path, Rect, bool]] = []
    if not layout.images:
        return rendered
    clean = _render_without_text(page)
    try:
        for index, (rect, behind) in enumerate(layout.images):
            if rect.width < 2 or rect.height < 2:
                continue
            source = clean[0] if clean is not None else page
            clip = pymupdf.Rect(rect.x0, rect.y0, rect.x1, rect.y1)
            pixmap = source.get_pixmap(
                matrix=pymupdf.Matrix(_RENDER_ZOOM, _RENDER_ZOOM), clip=clip, alpha=True
            )
            if pixmap.width < 2 or pixmap.height < 2:
                continue
            path = folder / f"form_{page.number}_{index}.png"
            pixmap.save(str(path))
            rendered.append((path, rect, behind))
    finally:
        if clean is not None:
            clean.close()
    return rendered


def _render_without_text(page):
    """复制一份删掉文字层的页面，用于渲染「只含图形」的图片。"""
    pymupdf = load_pymupdf()
    try:
        document = pymupdf.open()
        document.insert_pdf(page.parent, from_page=page.number, to_page=page.number)
        target = document[0]
        target.add_redact_annot(target.rect)
        target.apply_redactions(
            text=getattr(pymupdf, "PDF_REDACT_TEXT_REMOVE", 1),
            graphics=getattr(pymupdf, "PDF_REDACT_LINE_ART_NONE", 0),
            images=getattr(pymupdf, "PDF_REDACT_IMAGE_NONE", 0),
        )
        return document
    except Exception:  # pragma: no cover - 渲染副本失败时退回原页
        return None


def _set_page(section, page) -> None:
    from docx.shared import Pt

    section.page_width = Pt(page.rect.width)
    section.page_height = Pt(page.rect.height)
    section.left_margin = Pt(_MARGIN_LEFT)
    section.right_margin = Pt(1.0)
    section.top_margin = Pt(_MARGIN_TOP)
    section.bottom_margin = Pt(0.0)
    section.header_distance = Pt(0.0)
    section.footer_distance = Pt(0.0)


def _set_columns(section, widths: Sequence[float]) -> None:
    """设置分栏宽度（磅）。"""
    from docx.oxml import OxmlElement

    sectpr = section._sectPr
    cols = sectpr.find(f"{_W}cols")
    if cols is None:
        cols = OxmlElement("w:cols")
        sectpr.append(cols)
    for child in list(cols):
        cols.remove(child)
    cols.set(f"{_W}num", str(len(widths)))
    cols.set(f"{_W}equalWidth", "0")
    cols.set(f"{_W}space", "0")
    for width in widths:
        col = OxmlElement("w:col")
        col.set(f"{_W}w", str(int(width * TWIPS_PER_PT)))
        col.set(f"{_W}space", "0")
        cols.append(col)


def _tiny_paragraph(document, *, column_break: bool = False):
    """插入 1 磅高的空段落；可选带分栏符。"""
    from docx.oxml import OxmlElement

    paragraph = document.add_paragraph()
    ppr = paragraph._p.get_or_add_pPr()
    _sub(ppr, "spacing", before="0", line="20", lineRule="exact")
    if column_break:
        run = OxmlElement("w:r")
        rpr = _sub(run, "rPr")
        _sub(rpr, "sz", val="2")
        _sub(rpr, "szCs", val="2")
        _sub(run, "br", type="column")
        paragraph._p.append(run)
    return paragraph


def _append_block(document, node) -> None:
    """把节点插到 body 末尾（sectPr 之前）。"""
    body = document.element.body
    sectpr = body.find(f"{_W}sectPr")
    if sectpr is not None:
        sectpr.addprevious(node)
    else:  # pragma: no cover - 正常文档一定有 sectPr
        body.append(node)


def _add_outside_paragraphs(
    document,
    runs: list[TextRun],
    *,
    start_y: float,
    indent_base: float,
    align_right: bool = False,
    center_width: float | None = None,
) -> list:
    """把表格外的文字按坐标写成段落，返回新建的段落对象。

    `center_width` 给出当前栏宽时，段落用 `jc=center` 居中：把左缩进当作
    「居中点的偏移」——中心点 = (栏宽 + 左缩进) / 2，从而既满足 Word 的居中
    语义，又能落在 PDF 里的标题中心。
    """
    from docx.text.paragraph import Paragraph

    cursor = start_y
    paragraphs: list = []
    for line in _group_lines(runs):
        line.sort(key=lambda item: item.x0)
        size = max(item.size for item in line)
        line_height = max(size * 1.18, 6.0)
        tabs: list[float] = []
        for index in range(1, len(line)):
            if line[index].x0 - line[index - 1].x1 > _TAB_GAP_PT:
                tabs.append(max(0.0, line[index].x0 - indent_base))
        indent = max(0.0, line[0].x0 - indent_base)
        if center_width:
            line_center = (line[0].x0 + line[-1].x1) / 2 - indent_base
            indent = max(0.0, 2 * line_center - center_width)
        node = _paragraph_xml(
            line,
            indent_pt=indent,
            before_pt=max(0.0, line[0].y0 - cursor - 0.25 * size),
            line_pt=line_height,
            tabs=tabs,
            align_right=align_right,
            align_center=center_width is not None,
        )
        _append_block(document, node)
        paragraphs.append(Paragraph(cast(Any, node), document._body))
        cursor = max(cursor, line[0].y0 + line_height)
    return paragraphs


def _split_header(runs: list[TextRun]) -> tuple[list[TextRun], list[TextRun], list[TextRun]]:
    """把表格上方的文字分到「标题 / 标签 / 数值」三栏。"""
    title: list[TextRun] = []
    labels: list[TextRun] = []
    values: list[TextRun] = []
    for run in runs:
        if run.x0 < 430:
            title.append(run)
        elif run.x0 < 481:
            labels.append(run)
        else:
            values.append(run)
    return title, labels, values


def _write_page(document, page, layout: PageLayout) -> None:
    """写一页：三栏页眉 + 单栏正文（表格 + 页脚）。"""
    from docx.enum.section import WD_SECTION

    section = document.sections[-1]
    _set_page(section, page)
    _set_columns(section, _HEADER_COLUMNS)

    above = [run for run in layout.outside if run.center_y < layout.region.y0]
    below = [run for run in layout.outside if run.center_y >= layout.region.y0 and not run.vertical]
    vertical = [run for run in layout.outside if run.vertical]
    title, labels, values = _split_header(above)

    # 第一栏：标题（用居中语义 + 缩进偏移，落回 PDF 里的标题中心）。
    title_paragraphs = _add_outside_paragraphs(
        document,
        title,
        start_y=_MARGIN_TOP,
        indent_base=_MARGIN_LEFT,
        center_width=_HEADER_COLUMNS[0],
    )
    anchor_paragraph = title_paragraphs[0] if title_paragraphs else _tiny_paragraph(document)

    _tiny_paragraph(document, column_break=True)
    _add_outside_paragraphs(
        document,
        labels,
        start_y=_MARGIN_TOP,
        indent_base=_HEADER_COLUMNS[0] + _MARGIN_LEFT,
        align_right=True,
    )
    _tiny_paragraph(document, column_break=True)
    _add_outside_paragraphs(
        document,
        values,
        start_y=_MARGIN_TOP,
        indent_base=_MARGIN_LEFT + _HEADER_COLUMNS[0] + _HEADER_COLUMNS[1],
    )

    # 页眉三栏结束，切回单栏写表格。
    document.add_section(WD_SECTION.CONTINUOUS)
    _set_columns(document.sections[-1], (581.9,))
    # 分节符段落本身有行高，压到 1 磅，避免把表格往下推。
    if document.paragraphs:
        ppr = document.paragraphs[-1]._p.get_or_add_pPr()
        _sub(ppr, "spacing", before="0", line="20", lineRule="exact")
    _add_spacer(document, max(0.0, layout.region.y0 - 58.0))

    _build_table(document, layout)

    below_paragraphs = _add_outside_paragraphs(
        document,
        below,
        start_y=layout.region.y1,
        indent_base=_MARGIN_LEFT,
    )
    if not below_paragraphs:
        # Word 要求表格后面不能直接跟 sectPr，补一个 1 磅空段落。
        _tiny_paragraph(document)

    # 图片在 add_picture 时已嵌入文档包，渲染目录用完即删，不在系统临时目录按页残留。
    with tempfile.TemporaryDirectory(prefix="form-img-") as image_dir:
        folder = Path(image_dir)
        for path, rect, behind in _render_images(page, layout, folder):
            _add_anchor(document, anchor_paragraph, path, rect, behind)
    for index, run in enumerate(vertical):
        _add_vertical_textbox(anchor_paragraph, run, 9000 + page.number * 10 + index)
