"""语义文档模型 → 可重排 Word（.docx）渲染器。

只读取 `DocumentModel`，不解析 PDF，也不修改产物 XML 做保真修补，目标是把文档模型里已经
确定的结构直接写进 Word 原生结构：

- 标题使用 Word 内置 ``Heading 1``–``Heading 3`` 样式（导航窗格与自动目录可用）；
- 列表使用 Word 多级编号（``w:numbering``，有序/无序各自一个多级定义，每组重新编号）；
- 表格使用 ``Table Grid`` 样式，写入 ``tblHeader`` 表头行、``gridSpan``/``vMerge`` 合并、
  ``tblGrid`` 列宽与 ``trHeight`` 行高；
- 页眉页脚写入 Word 的页眉/页脚区域；
- 图注/表题使用内置 ``Caption`` 样式，图片按原位图字节嵌入；
- 字体经 ``pdf_font_map.map_font`` 映射，字号、粗斜体、颜色按源 run 设置；
- 公式有 LaTeX 时复用 ``converters/omml.py`` 转成可编辑 OMML，否则保留可编辑文本；
- 段前距、行距（源基线间距，按固定磅值）、首行缩进、对齐按模型设置。

本模块是纯库渲染器，不改变现有 PDF → Word 转换链路；由调用方显式传入 ``DocumentModel``。
"""

from __future__ import annotations

import base64
import io
import re
from collections import Counter
from collections.abc import Iterable
from pathlib import Path

from docx import Document
from docx.document import Document as DocumentObject
from docx.enum.table import WD_ROW_HEIGHT_RULE, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.opc.constants import CONTENT_TYPE as CT
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.opc.packuri import PackURI
from docx.opc.part import XmlPart
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Pt, RGBColor
from lxml import etree

from ...converters.fidelity.page_header import band_key
from ...converters.omml import latex_to_omml
from ...converters.pdf_font_map import map_font
from ..footnotes import footnote_body, footnote_marker
from ..model import (
    Align,
    DocumentModel,
    Figure,
    Footnote,
    Formula,
    ListBlock,
    Page,
    Paragraph,
    ParagraphRole,
    Region,
    RegionType,
    Run,
    Table,
)
from ._items import split_list_marker, table_grid

__all__ = ["render_docx", "write_docx"]

_DATA_URI_RE = re.compile(r"^data:image/[^;]+;base64,(?P<data>.+)$", re.DOTALL)
# XML 1.0 不允许 C0/C1 控制字符、孤立代理项与 U+FFFE/FFFF；PDF 文本层偶尔带这些字节。
_XML_ILLEGAL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff\ufffe\uffff]")


def _xml_safe(text: str) -> str:
    """移除会被 python-docx/lxml 拒绝写入的非法 XML 字符，保留正常文字与换行。"""
    if not text:
        return ""
    return _XML_ILLEGAL_RE.sub("", text)


_SKIP_REGION_TYPES = frozenset({RegionType.SEAL})
_ALIGN_MAP = {
    Align.ALIGN_LEFT: WD_ALIGN_PARAGRAPH.LEFT,
    Align.ALIGN_CENTER: WD_ALIGN_PARAGRAPH.CENTER,
    Align.ALIGN_RIGHT: WD_ALIGN_PARAGRAPH.RIGHT,
    Align.ALIGN_JUSTIFY: WD_ALIGN_PARAGRAPH.JUSTIFY,
}


def _style_or_default(document: DocumentObject, names: Iterable[str], fallback: str | None = None):
    styles = document.styles
    for name in names:
        try:
            return styles[name]
        except KeyError:
            continue
    return styles[fallback] if fallback else None


def _set_east_asia(r_element, font_name: str) -> None:
    r_pr = r_element.get_or_add_rPr()
    r_fonts = r_pr.get_or_add_rFonts()
    r_fonts.set(qn("w:eastAsia"), font_name)


def _apply_run_style(
    run, source: Run | None, *, default_font: str | None = None, default_size: float | None = None
) -> None:
    font_name = map_font(source.font) if source and source.font else default_font
    if font_name:
        run.font.name = font_name
        _set_east_asia(run._element, font_name)
    size = source.size if source and source.size else default_size
    if size and size > 0:
        run.font.size = Pt(min(max(float(size), 4.0), 200.0))
    if source is not None:
        if source.bold:
            run.bold = True
        if source.italic:
            run.italic = True
        if source.color is not None and 0 <= int(source.color) <= 0xFFFFFF:
            value = int(source.color)
            run.font.color.rgb = RGBColor((value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF)


def _apply_paragraph_format(paragraph, source: Paragraph | None) -> None:
    fmt = paragraph.paragraph_format
    if source is None:
        return
    if source.align in _ALIGN_MAP:
        paragraph.alignment = _ALIGN_MAP[source.align]
    if source.space_before is not None:
        fmt.space_before = Pt(max(float(source.space_before), 0.0))
    if source.line_spacing is not None and source.line_spacing > 0:
        # 模型记录的是相邻基线间距（点），写为固定行距（磅）以保持比例。
        fmt.line_spacing = Pt(float(source.line_spacing))
    if source.indent > 0:
        fmt.first_line_indent = Pt(float(source.indent))


class _FootnoteStore:
    """按需创建 ``word/footnotes.xml``，并生成正文引用与脚注条目。"""

    def __init__(self, document: DocumentObject) -> None:
        self.document = document
        self.part: XmlPart | None = None
        self.root: etree._Element | None = None
        self.next_id = 1

    def _ensure_part(self) -> None:
        if self.part is not None:
            return
        root = parse_xml(f"<w:footnotes {nsdecls('w')}></w:footnotes>")
        separator = parse_xml(
            f"<w:footnote {nsdecls('w')} w:type='separator' w:id='-1'>"
            "<w:p><w:pPr><w:spacing w:after='0' w:line='240' w:lineRule='auto'/></w:pPr>"
            "<w:r><w:separator/></w:r></w:p></w:footnote>"
        )
        continuation = parse_xml(
            f"<w:footnote {nsdecls('w')} w:type='continuationSeparator' w:id='0'>"
            "<w:p><w:pPr><w:spacing w:after='0' w:line='240' w:lineRule='auto'/></w:pPr>"
            "<w:r><w:continuationSeparator/></w:r></w:p></w:footnote>"
        )
        root.append(separator)
        root.append(continuation)
        package = self.document.part.package
        part = XmlPart(
            PackURI("/word/footnotes.xml"),
            CT.WML_FOOTNOTES,
            root,
            package,
        )
        self.document.part.relate_to(part, RT.FOOTNOTES)
        self.part = part
        self.root = root

    def add_reference(self, paragraph, footnote: Footnote) -> None:
        self._ensure_part()
        assert self.root is not None
        footnote_id = self.next_id
        self.next_id += 1
        run = paragraph.add_run()
        run.font.superscript = True
        reference = OxmlElement("w:footnoteReference")
        reference.set(qn("w:id"), str(footnote_id))
        run._r.append(reference)

        entry = OxmlElement("w:footnote")
        entry.set(qn("w:id"), str(footnote_id))
        p = OxmlElement("w:p")
        p_pr = OxmlElement("w:pPr")
        spacing = OxmlElement("w:spacing")
        spacing.set(qn("w:after"), "0")
        spacing.set(qn("w:line"), "240")
        spacing.set(qn("w:lineRule"), "auto")
        p_pr.append(spacing)
        p.append(p_pr)
        ref_run = OxmlElement("w:r")
        ref_rpr = OxmlElement("w:rPr")
        vert = OxmlElement("w:vertAlign")
        vert.set(qn("w:val"), "superscript")
        ref_rpr.append(vert)
        ref_run.append(ref_rpr)
        ref_run.append(OxmlElement("w:footnoteRef"))
        p.append(ref_run)
        body_text = _xml_safe(footnote_body(footnote.paragraph.text))
        if body_text:
            text_run = OxmlElement("w:r")
            text_node = OxmlElement("w:t")
            text_node.set(qn("xml:space"), "preserve")
            text_node.text = " " + body_text.replace("\n", " ")
            text_run.append(text_node)
            p.append(text_run)
        entry.append(p)
        self.root.append(entry)


def _add_runs(
    paragraph,
    source: Paragraph,
    default_font: str | None,
    default_size: float | None,
    *,
    footnote_store: _FootnoteStore | None = None,
):
    if not source.runs:
        text = _xml_safe(source.text)
        if text:
            _apply_run_style(
                paragraph.add_run(text.replace("\n", " ")),
                None,
                default_font=default_font,
                default_size=default_size,
            )
        return
    by_run: dict[int, list[Footnote]] = {}
    for item in source.footnotes:
        if item.reference_run >= 0:
            by_run.setdefault(item.reference_run, []).append(item)
    for run_index, source_run in enumerate(source.runs):
        safe_text = _xml_safe(source_run.text)
        attached = by_run.get(run_index, [])
        if attached and footnote_store is not None:
            for footnote in attached:
                footnote_store.add_reference(paragraph, footnote)
            markers = {footnote.marker.strip() for footnote in attached}
            stripped = safe_text.strip()
            if not stripped or stripped in markers:
                continue
        if not safe_text:
            continue
        run = paragraph.add_run(safe_text.replace("\n", " "))
        _apply_run_style(run, source_run, default_font=default_font, default_size=default_size)


def _numbering_element(document: DocumentObject):
    return document.part.numbering_part.element


def _add_abstract_numbering(document: DocumentObject, *, ordered: bool) -> int:
    numbering = _numbering_element(document)
    used = [
        int(element.get(qn("w:abstractNumId")))
        for element in numbering.findall(qn("w:abstractNum"))
        if element.get(qn("w:abstractNumId")) is not None
    ]
    abstract_id = max(used, default=-1) + 1
    abstract = OxmlElement("w:abstractNum")
    abstract.set(qn("w:abstractNumId"), str(abstract_id))
    multi = OxmlElement("w:multiLevelType")
    multi.set(qn("w:val"), "hybridMultilevel")
    abstract.append(multi)
    bullets = ("•", "○", "▪", "•", "○", "▪")
    for level in range(6):
        lvl = OxmlElement("w:lvl")
        lvl.set(qn("w:ilvl"), str(level))
        start = OxmlElement("w:start")
        start.set(qn("w:val"), "1")
        lvl.append(start)
        num_fmt = OxmlElement("w:numFmt")
        num_fmt.set(qn("w:val"), "decimal" if ordered else "bullet")
        lvl.append(num_fmt)
        lvl_text = OxmlElement("w:lvlText")
        if ordered:
            lvl_text.set(qn("w:val"), ".".join(f"%{index + 1}" for index in range(level + 1)) + ".")
        else:
            lvl_text.set(qn("w:val"), bullets[level])
        lvl.append(lvl_text)
        lvl_jc = OxmlElement("w:lvlJc")
        lvl_jc.set(qn("w:val"), "left")
        lvl.append(lvl_jc)
        p_pr = OxmlElement("w:pPr")
        ind = OxmlElement("w:ind")
        ind.set(qn("w:left"), str(420 * (level + 1)))
        ind.set(qn("w:hanging"), "360")
        p_pr.append(ind)
        lvl.append(p_pr)
        abstract.append(lvl)
    first_num = numbering.find(qn("w:num"))
    if first_num is not None:
        first_num.addprevious(abstract)
    else:
        numbering.append(abstract)
    return abstract_id


def _new_num_id(document: DocumentObject, abstract_id: int) -> int:
    numbering = _numbering_element(document)
    used = [
        int(element.get(qn("w:numId")))
        for element in numbering.findall(qn("w:num"))
        if element.get(qn("w:numId")) is not None
    ]
    num_id = max(used, default=0) + 1
    num = OxmlElement("w:num")
    num.set(qn("w:numId"), str(num_id))
    abstract_ref = OxmlElement("w:abstractNumId")
    abstract_ref.set(qn("w:val"), str(abstract_id))
    num.append(abstract_ref)
    override = OxmlElement("w:lvlOverride")
    override.set(qn("w:ilvl"), "0")
    start_override = OxmlElement("w:startOverride")
    start_override.set(qn("w:val"), "1")
    override.append(start_override)
    num.append(override)
    numbering.append(num)
    return num_id


def _apply_numbering(paragraph, num_id: int, level: int) -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    num_pr = OxmlElement("w:numPr")
    ilvl = OxmlElement("w:ilvl")
    ilvl.set(qn("w:val"), str(min(max(level, 0), 5)))
    num_id_element = OxmlElement("w:numId")
    num_id_element.set(qn("w:val"), str(num_id))
    num_pr.append(ilvl)
    num_pr.append(num_id_element)
    p_pr.append(num_pr)


def _add_table(document: DocumentObject, table: Table, available_pt: float) -> None:
    grid = table_grid(table)
    if grid is None:
        return
    if len(table.column_widths) == grid.cols and all(w > 0 for w in table.column_widths):
        column_widths = list(table.column_widths)
    else:
        weights: list[float] = []
        for col in range(grid.cols):
            longest = max(
                (
                    len(cell.text.strip())
                    for (row, cell_col), cell in grid.cells.items()
                    if cell_col == col
                ),
                default=4,
            )
            weights.append(float(min(max(longest, 4), 40)))
        total_weight = sum(weights) or 1.0
        box_width = table.provenance.box.width if table.provenance.box.width > 0 else available_pt
        column_widths = [box_width * weight / total_weight for weight in weights]
    total_width = sum(column_widths)
    max_width = available_pt if available_pt > 0 else total_width
    if total_width > max_width > 0:
        scale = max_width / total_width
        column_widths = [w * scale for w in column_widths]

    word_table = document.add_table(rows=grid.rows, cols=grid.cols)
    style = _style_or_default(document, ("Table Grid",), fallback="Normal Table")
    if style is not None:
        word_table.style = style
    word_table.alignment = WD_TABLE_ALIGNMENT.CENTER
    word_table.autofit = False
    tbl_pr = word_table._tbl.tblPr
    layout = OxmlElement("w:tblLayout")
    layout.set(qn("w:type"), "fixed")
    tbl_look = tbl_pr.find(qn("w:tblLook"))
    if tbl_look is not None:
        tbl_look.addprevious(layout)
    else:
        tbl_pr.append(layout)
    for index, width in enumerate(column_widths):
        word_table.columns[index].width = Pt(max(width, 1.0))
    row_heights = list(table.row_heights)
    if len(row_heights) != grid.rows:
        box_height = table.provenance.box.height if table.provenance.box.height > 0 else None
        row_heights = [box_height / grid.rows if box_height else 0.0] * grid.rows

    for row_index in range(grid.rows):
        word_row = word_table.rows[row_index]
        for col_index in range(grid.cols):
            word_row.cells[col_index].width = Pt(max(column_widths[col_index], 1.0))
        if row_heights[row_index] > 0:
            word_row.height = Pt(max(row_heights[row_index], 4.0))
            word_row.height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
        if row_index < grid.header_rows:
            tr_pr = word_row._tr.get_or_add_trPr()
            header = OxmlElement("w:tblHeader")
            tr_pr.append(header)

    for (row, col), cell in sorted(grid.cells.items()):
        target = word_table.cell(row, col)
        end_row = row + int(cell.row_span) - 1
        end_col = col + int(cell.col_span) - 1
        if end_row > row or end_col > col:
            target = target.merge(word_table.cell(end_row, end_col))
        target.text = _xml_safe(cell.text).replace("\n", " ").strip()
        for paragraph in target.paragraphs:
            for run in paragraph.runs:
                if cell.is_header or row < grid.header_rows:
                    run.bold = True


def _figure_bytes(image_ref: str | None) -> bytes | None:
    if not image_ref:
        return None
    match = _DATA_URI_RE.match(image_ref.strip())
    if match:
        try:
            return base64.b64decode(match.group("data"))
        except Exception:
            return None
    path = Path(image_ref)
    try:
        if path.is_file():
            return path.read_bytes()
    except OSError:
        return None
    return None


def _add_figure(
    document: DocumentObject,
    figure: Figure,
    source_paragraph: Paragraph | None,
    default_font: str | None,
    default_size: float | None,
    available_pt: float,
) -> None:
    caption = _xml_safe(figure.caption.text.strip()) if figure.caption is not None else ""
    above = bool(figure.caption.above) if figure.caption is not None else False
    caption_style = _style_or_default(document, ("Caption",), fallback="Normal")
    if caption and above:
        cap = document.add_paragraph(style=caption_style)
        cap.add_run(caption)
    image_bytes = _figure_bytes(figure.image_ref)
    if image_bytes:
        paragraph = document.add_paragraph()
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = paragraph.add_run()
        width = figure.provenance.box.width if figure.provenance.box.width > 0 else available_pt
        width = min(width, available_pt) if available_pt > 0 else width
        try:
            run.add_picture(io.BytesIO(image_bytes), width=Pt(max(width, 12.0)))
        except Exception:
            paragraph.add_run("[图片]")
    if caption and not above:
        cap = document.add_paragraph(style=caption_style)
        cap.add_run(caption)


def _add_formula(document: DocumentObject, formula: Formula, source: Paragraph | None) -> None:
    paragraph = document.add_paragraph()
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    if formula.latex:
        try:
            paragraph._p.append(latex_to_omml(_xml_safe(formula.latex)))
            return
        except Exception:
            pass
    text = _xml_safe(formula.text or formula.latex or "").strip()
    if text:
        run = paragraph.add_run(text.replace("\n", " "))
        if source is not None and source.runs:
            _apply_run_style(run, source.runs[0])


def _dimensionless_str(value: str | None) -> str:
    return " ".join((value or "").split())


def _page_chrome(model: DocumentModel, region_type: RegionType) -> list[str]:
    """只保留跨页重复出现的页眉/页脚文本（≥3 页且 ≥60% 页命中）。

    版面规则会把页顶/页底孤立短行、页底小字注释也标成 HEADER/FOOTER；直接收集
    会把某一页的正文片段写进整份文档的 Word 页眉/页脚。这里在渲染前按归一化
    文本做跨页频次复核：孤立行不提升为页眉页脚，由正文遍历按普通段落保留。
    """
    pages = model.pages
    if len(pages) < 3:
        return []
    threshold = max(3, int(len(pages) * 0.6 + 0.5))
    order: list[str] = []
    pages_seen: Counter[str] = Counter()
    texts: dict[str, Counter[str]] = {}
    for page in pages:
        seen: set[str] = set()
        for region in page.regions:
            if region.type is not region_type:
                continue
            if isinstance(region.block, Paragraph):
                text = region.block.text
            else:
                text = " ".join(line.text.strip() for line in region.lines if line.text.strip())
            text = _dimensionless_str(text)
            if not text:
                continue
            key = band_key(text)
            if not key or not key.replace("#", "").strip():
                continue
            if key in seen:
                continue
            seen.add(key)
            if key not in texts:
                order.append(key)
                texts[key] = Counter()
            pages_seen[key] += 1
            texts[key][text] += 1
    lines: list[str] = []
    for key in order:
        if pages_seen[key] < threshold:
            continue
        # 页码型变化（第1页/第2页、S5/S16 等）不能写成静态文本，排除在页眉页脚之外。
        no_space_texts = {"".join(text.split()) for text in texts[key]}
        if len(no_space_texts) != 1:
            continue
        lines.append(texts[key].most_common(1)[0][0])
        if len(lines) >= 6:
            break
    return lines


_PAGE_NUMBER_ONLY_RE = re.compile(
    r"^\s*(?:第\s*\d+\s*页(?:\s*[/／,，]?\s*共\s*\d+\s*页)?|"
    r"[-–—]?\s*\d{1,4}\s*[-–—]?|\d{1,3}\s*/\s*\d{1,3}|[ivxlcdm]{1,6})\s*$",
    re.IGNORECASE,
)


def _is_page_number_text(text: str) -> bool:
    return bool(_PAGE_NUMBER_ONLY_RE.match(text.strip()))


def _region_chrome_text(region: Region) -> str:
    if isinstance(region.block, Paragraph):
        return _dimensionless_str(region.block.text)
    return _dimensionless_str(
        " ".join(line.text.strip() for line in region.lines if line.text.strip())
    )


def _page_chrome_keys(page: Page, region_type: RegionType) -> set[str]:
    keys: set[str] = set()
    for region in page.regions:
        if region.type is not region_type:
            continue
        text = _region_chrome_text(region)
        key = band_key(text)
        if key and key.replace("#", "").strip() and not _is_page_number_text(text):
            keys.add(key)
    return keys


def _write_chrome(
    container,
    texts: list[str],
    document: DocumentObject,
    style_names: tuple[str, ...],
) -> None:
    container.is_linked_to_previous = False
    paragraph = container.paragraphs[0] if container.paragraphs else container.add_paragraph()
    paragraph.text = ""
    style = _style_or_default(document, style_names)
    if style is not None:
        paragraph.style = style
    for index, text in enumerate(texts):
        safe_text = _xml_safe(text)
        if index == 0:
            paragraph.add_run(safe_text)
        else:
            container.add_paragraph(safe_text, style=style)


def _first_page_bounds(page: Page | None) -> tuple[float, float, float, float]:
    if page is None:
        return 0.0, 0.0, 0.0, 0.0
    boxes = [
        region.box
        for region in page.regions
        if region.type
        in (
            RegionType.TITLE,
            RegionType.BODY,
            RegionType.TABLE,
            RegionType.FIGURE,
            RegionType.LIST,
            RegionType.FORMULA,
        )
    ]
    if not boxes:
        return 0.0, 0.0, 0.0, 0.0
    return (
        min(box.x0 for box in boxes),
        min(box.y0 for box in boxes),
        max(box.x1 for box in boxes),
        max(box.y1 for box in boxes),
    )


def _setup_document(
    model: DocumentModel, header_texts: list[str], footer_texts: list[str]
) -> tuple[DocumentObject, str | None, float | None, float]:
    document = Document()
    section = document.sections[0]
    page = model.pages[0] if model.pages else None
    page_width = float(page.width) if page and page.width > 0 else 595.0
    page_height = float(page.height) if page and page.height > 0 else 842.0
    section.page_width = Pt(page_width)
    section.page_height = Pt(page_height)
    min_x0, min_y0, max_x1, max_y1 = _first_page_bounds(page)
    left = min(max(min_x0, 18.0), page_width * 0.25) if min_x0 > 0 else 54.0
    top = min(max(min_y0, 18.0), page_height * 0.25) if min_y0 > 0 else 54.0
    right = min(max(page_width - max_x1, 18.0), page_width * 0.25) if max_x1 > 0 else left
    bottom = min(max(page_height - max_y1, 18.0), page_height * 0.25) if max_y1 > 0 else top
    section.left_margin = Pt(left)
    section.right_margin = Pt(right)
    section.top_margin = Pt(top)
    section.bottom_margin = Pt(bottom)
    section.header_distance = Pt(min(top, 18.0))
    section.footer_distance = Pt(min(bottom, 18.0))
    available_pt = max(page_width - left - right, 72.0)

    _write_chrome(section.header, header_texts, document, ("Header",))
    _write_chrome(section.footer, footer_texts, document, ("Footer",))
    if model.pages:
        first_header_keys = _page_chrome_keys(model.pages[0], RegionType.HEADER)
        first_footer_keys = _page_chrome_keys(model.pages[0], RegionType.FOOTER)
        header_keys = {band_key(_dimensionless_str(text)) for text in header_texts}
        footer_keys = {band_key(_dimensionless_str(text)) for text in footer_texts}
        if header_keys - first_header_keys or footer_keys - first_footer_keys:
            section.different_first_page_header_footer = True
            _write_chrome(
                section.first_page_header,
                [
                    text
                    for text in header_texts
                    if band_key(_dimensionless_str(text)) in first_header_keys
                ],
                document,
                ("Header",),
            )
            _write_chrome(
                section.first_page_footer,
                [
                    text
                    for text in footer_texts
                    if band_key(_dimensionless_str(text)) in first_footer_keys
                ],
                document,
                ("Footer",),
            )

    default_font: str | None = None
    default_size: float | None = None
    for block in model.iter_blocks():
        if isinstance(block, Paragraph):
            for source_run in block.runs:
                if source_run.font:
                    default_font = map_font(source_run.font)
                if source_run.size:
                    default_size = float(source_run.size)
                break
        if default_font or default_size:
            break
    normal = _style_or_default(document, ("Normal",))
    if normal is not None:
        if default_font:
            normal.font.name = default_font
            _set_east_asia(normal.element, default_font)
        if default_size and default_size > 0:
            normal.font.size = Pt(default_size)
    if model.source_name:
        document.core_properties.title = _xml_safe(model.source_name)
    return document, default_font, default_size, available_pt


def _render_region_paragraph(
    document: DocumentObject,
    paragraph: Paragraph,
    region: Region,
    default_font: str | None,
    default_size: float | None,
    footnote_store: _FootnoteStore | None = None,
) -> None:
    text = paragraph.text.strip()
    if not text:
        return
    if paragraph.role is ParagraphRole.HEADING or region.type is RegionType.TITLE:
        level = min(max(int(paragraph.level or 1), 1), 3)
        style = _style_or_default(document, (f"Heading {level}",), fallback="Normal")
        word_paragraph = document.add_paragraph(style=style)
        _apply_paragraph_format(word_paragraph, paragraph)
        _add_runs(
            word_paragraph,
            paragraph,
            default_font,
            default_size,
            footnote_store=footnote_store,
        )
        return
    if paragraph.role is ParagraphRole.CAPTION or region.type is RegionType.CAPTION:
        style = _style_or_default(document, ("Caption",), fallback="Normal")
        word_paragraph = document.add_paragraph(style=style)
        _apply_paragraph_format(word_paragraph, paragraph)
        _add_runs(
            word_paragraph,
            paragraph,
            default_font,
            default_size,
            footnote_store=footnote_store,
        )
        return
    word_paragraph = document.add_paragraph()
    _apply_paragraph_format(word_paragraph, paragraph)
    word_paragraph.paragraph_format.space_after = Pt(0)
    _add_runs(
        word_paragraph,
        paragraph,
        default_font,
        default_size,
        footnote_store=footnote_store,
    )


def _render_list_item(
    document: DocumentObject,
    paragraph: Paragraph,
    ordered: bool,
    num_id: int,
) -> None:
    _, body = split_list_marker(paragraph.text)
    body = body or paragraph.text.strip()
    if not body:
        return
    word_paragraph = document.add_paragraph()
    word_paragraph.paragraph_format.space_after = Pt(0)
    _apply_numbering(word_paragraph, num_id, paragraph.list_level)
    if paragraph.indent > 0:
        word_paragraph.paragraph_format.first_line_indent = Pt(float(paragraph.indent))
    first_run = paragraph.runs[0] if paragraph.runs else None
    run = word_paragraph.add_run(_xml_safe(body).replace("\n", " "))
    _apply_run_style(run, first_run)
    _ = ordered


def _walk_model(
    document: DocumentObject,
    model: DocumentModel,
    default_font: str | None,
    default_size: float | None,
    available_pt: float,
    header_keys: set[str],
    footer_keys: set[str],
) -> None:
    abstract_ids: dict[bool, int] = {}
    active_list: tuple[bool, int] | None = None
    caption_style = _style_or_default(document, ("Caption",), fallback="Normal")
    footnote_store = _FootnoteStore(document)
    linked_footnotes: set[tuple[int, str, str]] = set()
    for page in model.pages:
        for region in page.regions:
            block = region.block
            if isinstance(block, Paragraph):
                for footnote in block.footnotes:
                    linked_footnotes.add(
                        (page.index, footnote.marker, footnote.paragraph.text.strip())
                    )

    def get_abstract(ordered: bool) -> int:
        if ordered not in abstract_ids:
            abstract_ids[ordered] = _add_abstract_numbering(document, ordered=ordered)
        return abstract_ids[ordered]

    for page in model.pages:
        for region in page.regions:
            if region.type in _SKIP_REGION_TYPES:
                continue
            if region.type in (RegionType.HEADER, RegionType.FOOTER):
                if isinstance(region.block, Paragraph):
                    chrome_text = region.block.text
                else:
                    chrome_text = " ".join(
                        line.text.strip() for line in region.lines if line.text.strip()
                    )
                key = band_key(_dimensionless_str(chrome_text))
                accepted = header_keys if region.type is RegionType.HEADER else footer_keys
                if key in accepted or _is_page_number_text(chrome_text):
                    continue
                # 未通过跨页复核的孤立页顶/页底行按普通段落保留，避免正文丢失。
            block = region.block
            if isinstance(block, Paragraph):
                if region.type is RegionType.FOOTNOTE:
                    marker = footnote_marker(block.text) or ""
                    if (page.index, marker, block.text.strip()) in linked_footnotes:
                        continue
                text = block.text.strip()
                if not text:
                    continue
                is_list = block.role is ParagraphRole.LIST_ITEM or region.type is RegionType.LIST
                if is_list:
                    kind, _ = split_list_marker(text)
                    ordered = kind == "ordered"
                    if active_list is None or active_list[0] != ordered:
                        active_list = (ordered, _new_num_id(document, get_abstract(ordered)))
                    _render_list_item(document, block, ordered, active_list[1])
                    continue
                active_list = None
                _render_region_paragraph(
                    document,
                    block,
                    region,
                    default_font,
                    default_size,
                    footnote_store,
                )
                continue
            active_list = None
            if isinstance(block, Table):
                caption = block.caption
                if caption is not None and caption.text.strip():
                    cap = document.add_paragraph(style=caption_style)
                    _add_runs(cap, caption, default_font, default_size)
                _add_table(document, block, available_pt)
                continue
            if isinstance(block, Figure):
                source_paragraph = None
                _add_figure(
                    document,
                    block,
                    source_paragraph,
                    default_font,
                    default_size,
                    available_pt,
                )
                continue
            if isinstance(block, Formula):
                _add_formula(document, block, None)
                continue
            if isinstance(block, ListBlock):
                for item in block.items:
                    text = item.text.strip()
                    if not text:
                        continue
                    kind, _ = split_list_marker(text)
                    ordered = kind == "ordered" if not block.ordered else True
                    if active_list is None or active_list[0] != ordered:
                        active_list = (ordered, _new_num_id(document, get_abstract(ordered)))
                    _render_list_item(document, item, ordered, active_list[1])
                continue
            # 没有块对象的区域按区域类型兜底。
            text = " ".join(line.text.strip() for line in region.lines if line.text.strip()).strip()
            if not text:
                continue
            text = _xml_safe(text)
            if region.type in (RegionType.TITLE,):
                style = _style_or_default(document, ("Heading 1",), fallback="Normal")
                paragraph = document.add_paragraph(style=style)
                paragraph.add_run(text.strip())
                continue
            paragraph = document.add_paragraph()
            paragraph.add_run(text.strip())


def render_docx(
    model: DocumentModel,
    *,
    header_texts: list[str] | None = None,
    footer_texts: list[str] | None = None,
) -> bytes:
    """把文档模型渲染成可重排 Word 文档，返回 ``.docx`` 字节。"""
    headers = (
        list(header_texts) if header_texts is not None else _page_chrome(model, RegionType.HEADER)
    )
    footers = (
        list(footer_texts) if footer_texts is not None else _page_chrome(model, RegionType.FOOTER)
    )
    document, default_font, default_size, available_pt = _setup_document(model, headers, footers)
    header_keys = {band_key(_dimensionless_str(text)) for text in headers}
    footer_keys = {band_key(_dimensionless_str(text)) for text in footers}
    _walk_model(
        document,
        model,
        default_font,
        default_size,
        available_pt,
        header_keys,
        footer_keys,
    )
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def write_docx(
    model: DocumentModel,
    target: str | Path,
    *,
    header_texts: list[str] | None = None,
    footer_texts: list[str] | None = None,
) -> Path:
    """把文档模型写为可重排 ``.docx`` 文件。"""
    path = Path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(render_docx(model, header_texts=header_texts, footer_texts=footer_texts))
    return path
