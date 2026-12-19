"""流式源行锁定 pass：把源 PDF 的每一行锁进 Word 段落行。

pdf2docx 生成的是「一个段落若干 run」，Word 重新排版时会按自己的字宽/避头尾
规则换行，导致可编辑产物（flow）的每行起点、行宽和分页持续漂移。这里对**单栏、
纯文本、无复杂对象**的页面做保守重排：

1. 按基线合并源 PDF 文本碎片，得到逻辑源行（文本、x、基线、字号、原始 spans）；
2. 对每个纯文本 Word 段落，把段落去空白文本与连续源行严格比对（唯一、同页）；
3. 按字号变化与行距突变把连续源行拆回逻辑段落；
4. 段内用 ``<w:br/>`` 强制在源行尾断行，用行宽补偿 ``w:spacing`` 对齐行宽，
   用基线差重算段前距与 ``exact`` 行距，并按源行 x 重设左右/首行缩进。

只处理能精确对齐的段落；多栏页、含图页、含超链接/域/图片的段落跳过，
保持原样。含 OMML 公式的段落不能改写 run，但会按可见公式文本匹配源行后
重算段前距与行距，避免公式段落保留 pdf2docx 的松散间距把整页顶开。
单栏判定与语言无关：英文/数学单栏论文只要正文行跨过页面中线即可启用；
真双栏/多栏页正文收在各自栏内、跨中线比例接近 0。
"""

from __future__ import annotations

import re
from collections import Counter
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


def _has_cjk(text: str) -> bool:
    return any(
        "\u4e00" <= char <= "\u9fff" or "\u3000" <= char <= "\u303f" or "\uff00" <= char <= "\uffef"
        for char in text
    )


def _ascii_code_char(char: str) -> bool:
    """ASCII 字母数字或代码标点；用于判断字符间隙是否可能是英文词空格。"""
    return char.isascii() and (char.isalnum() or char in "._-/:()[]{}#,;=+*")


def _span_text_and_space_flags(span: dict) -> tuple[str, list[bool] | None]:
    """读取 rawdict span 文本，并按真实字符位置标记每个非空字符前是否应保留空格。

    PyMuPDF 的普通 dict 文本会把逐字形定位的 ASCII 标识符（如 ``RANCLI``、
    ``queryCellpower``）也插入空格；pdf2docx 可能进一步把这些空格写进 DOCX。
    Word 会把它们当成可折行点，在密集中文代码行里产生 ``pow/er`` 孤儿行。
    rawdict 不生成这类推断空格，只有真实空格字符或明显大于字形侧轴承的词间距
    才标记为词边界。
    """
    chars = span.get("chars")
    if chars is None:
        return str(span.get("text") or ""), None

    text_parts: list[str] = []
    flags: list[bool] = []
    size = float(span.get("size") or 10.0)
    previous_x1: float | None = None
    previous_visible = ""
    explicit_space = False

    for char_info in chars:
        char = str(char_info.get("c") or "")
        if not char:
            continue
        bbox = char_info.get("bbox") or (0.0, 0.0, 0.0, 0.0)
        x0, _y0, x1, _y1 = (float(value) for value in bbox)
        if char.isspace():
            # PyMuPDF 会按字符间距合成空格（synthetic=True）；逐字形排版的
            # 标识符内部也可能被插入这种空格，不能直接当作真实词边界，也不写进
            # 行文本，否则行宽补偿会把伪空格也计进自然宽度。真实词间距由下方
            # 几何阈值统一判断，只有 PDF 自带空格字符才直接保留。
            if not char_info.get("synthetic"):
                text_parts.append(char)
                explicit_space = True
            previous_x1 = x1
            continue
        text_parts.append(char)

        if not flags:
            flags.append(explicit_space)
        else:
            gap = x0 - previous_x1 if previous_x1 is not None else 0.0
            geometric_word_gap = (
                gap >= max(1.6, size * 0.18)
                and _ascii_code_char(previous_visible)
                and _ascii_code_char(char)
            )
            flags.append(explicit_space or geometric_word_gap)

        explicit_space = False
        previous_x1 = x1
        previous_visible = char

    return "".join(text_parts), flags


def _source_space_flags(line: dict) -> list[bool]:
    """返回与 ``line['compact']`` 对齐的“字符前是否有真实空格”标记。"""
    compact = str(line.get("compact") or "")
    stored = line.get("space_before")
    if isinstance(stored, list) and len(stored) == len(compact):
        return [bool(value) for value in stored]

    flags: list[bool] = []
    seen = False
    pending_space = False
    for char in str(line.get("text") or ""):
        if char.isspace():
            if seen:
                pending_space = True
            continue
        flags.append(seen and pending_space)
        pending_space = False
        seen = True
    if len(flags) != len(compact):
        return [False] * len(compact)
    return flags


def _filter_existing_spaces(
    text: str,
    space_flags: list[bool],
    compact_cursor: int,
) -> tuple[str, int]:
    """删除 DOCX 中对应源 PDF 伪字符间隙的空格，并折叠连续空格。

    ``compact_cursor`` 是当前片段之前已经处理的非空字符数；空格本身不推进游标，
    它是否保留由下一个非空字符对应的源行标记决定。制表位（``w:tab``）不在此处理。
    """
    output: list[str] = []
    cursor = compact_cursor
    for char in text:
        if char in (" ", "\u00a0"):
            allowed = cursor >= len(space_flags) or space_flags[cursor]
            if allowed and (not output or output[-1] not in (" ", "\u00a0")):
                output.append(" ")
            continue
        output.append(char)
        if not char.isspace():
            cursor += 1
    return "".join(output), cursor


def _source_gap_offsets(line: dict) -> dict[int, float]:
    """返回源行内明显水平空档：compact 字符边界 → 后继 span 的起始 x 坐标。"""
    spans = line.get("raw", {}).get("spans") or []
    gaps: dict[int, float] = {}
    cursor = 0
    previous_x1: float | None = None
    previous_size = float(line.get("size") or 12.0)
    for span in spans:
        text = _compact(str(span.get("text") or ""))
        bbox = span.get("bbox")
        if not bbox:
            continue
        x0 = float(bbox[0])
        x1 = float(bbox[2])
        if not text:
            # 纯空白 span（真实 NBSP / 已剔除的合成空格）只推进当前右边界；
            # 否则会把两端对齐的行内字距误判成段号制表空档。
            if previous_x1 is not None:
                previous_x1 = max(previous_x1, x1)
            continue
        span_size = float(span.get("size") or previous_size)
        if previous_x1 is not None and cursor > 0:
            threshold = max(8.0, max(previous_size, span_size) * 0.65)
            if x0 - previous_x1 >= threshold:
                gaps[cursor] = x0
        cursor += len(text)
        previous_x1 = x1
        previous_size = span_size
    return gaps


def _source_gap_positions(line: dict) -> set[int]:
    """返回源行内相邻 span 存在明显水平空档的 compact 字符边界。

    专利 PDF 的段号 ``[0021]``（10.5pt）与正文（12pt）会被合并成同一源行以保持
    同段，但 pdf2docx 丢掉水平 gap 后两段文字直接贴在一起；若已有 w:tab 则保留，
    这里只把源 PDF 的真实水平空档标记出来，重写时补一个制表位。
    """
    return set(_source_gap_offsets(line))


def _dominant_baseline(spans: list[dict], fallback: float) -> float:
    """取行内字符数最多的基线作为物理行基线。

    分式/根号会把分子分母拆成不同 baseline 的 span；第一个 span 常是 7pt 的
    分式分子或分母（比正文基线偏 3–4pt），直接拿它做行基线会把同一视觉行
    拆成两条源行，并让 Word 多换一行。按字符数投票，正文主基线最稳。
    """
    weights: dict[float, tuple[int, float]] = {}
    for span in spans:
        text = str(span.get("text") or "")
        if not text.strip():
            continue
        y = float((span.get("origin") or (0.0, fallback))[1])
        key = round(y, 1)
        count, max_size = weights.get(key, (0, 0.0))
        weights[key] = (
            count + len(text.strip()),
            max(max_size, float(span.get("size") or 0.0)),
        )
    if not weights:
        return fallback
    return max(weights.items(), key=lambda item: (item[1][0], item[1][1], -item[0]))[0]


_PAGE_NUMBER = re.compile(r"^\d{1,4}$")
_LABEL_TAB_GROUP = re.compile(r"\[\d{2,}\][ \u00a0]*\t+")


def _is_repeated_label_tab_sequence(text: str) -> bool:
    """识别被 pdf2docx 合并到同一段的多个「[0001]<Tab>正文」专利段落。

    多列表格行也使用 Tab 分列，但 Tab 前是短单元格内容；专利合并段的 Tab 组
    紧跟方括号段号（段号与 Tab 间可能有空格），部分段号因 Word 制表位还会连续写两个 Tab。至少有两组且
    所有 Tab 都属于段号引导 Tab 时，才按正文源行处理，避免误放真实表格行。
    """
    matches = list(_LABEL_TAB_GROUP.finditer(text))
    if len(matches) < 2:
        return False
    remaining = _LABEL_TAB_GROUP.sub("", text)
    return "\t" not in remaining


def _footer_page_numbers(pages: list[dict]) -> tuple[list[tuple[int, int, str]], int | None]:
    """识别每页底部连续页码，返回 [(源页序号, 页码值, 原文)] 与固定偏移。"""
    found: list[tuple[int, int, str]] = []
    for index, page in enumerate(pages):
        lines = page.get("lines") or []
        if not lines:
            continue
        bottom = max(lines, key=lambda line: line["by"])
        text = str(bottom.get("compact") or "")
        if not _PAGE_NUMBER.match(text):
            continue
        if float(bottom.get("y") or 0.0) < float(page.get("height") or 0.0) * 0.78:
            continue
        found.append((index, int(text), text))
    if len(found) < 3:
        return [], None
    offsets = {value - (index + 1) for index, value, _ in found}
    if len(offsets) != 1:
        return [], None
    return found, offsets.pop()


def _top_band_keys(pages: list[dict]) -> set[str]:
    """反复出现在页顶的页眉文本（跨页合并后没有分节符时用来定位页码段）。"""
    keys = [str(page["lines"][0].get("compact") or "") for page in pages if page.get("lines")]
    threshold = max(3, int(len(pages) * 0.6 + 0.5))
    counts = Counter(key for key in keys if len(key) >= 4)
    return {key for key, count in counts.items() if count >= threshold}


def _add_footer_page_field(document) -> None:
    """把正文里的天然页码迁到 Word 页脚域，避免页码正文多占一行导致分页漂移。"""
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Pt

    for index, section in enumerate(document.sections):
        section.footer_distance = Pt(0)
        if index > 0 and section.footer.is_linked_to_previous:
            continue
        footer = section.footer
        paragraph = footer.paragraphs[0] if footer.paragraphs else footer.add_paragraph()
        paragraph.text = ""
        paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        paragraph.paragraph_format.space_before = Pt(0)
        paragraph.paragraph_format.space_after = Pt(0)
        paragraph.paragraph_format.line_spacing = Pt(4)
        field = OxmlElement("w:fldSimple")
        field.set(qn("w:instr"), " PAGE ")
        run = OxmlElement("w:r")
        rpr = OxmlElement("w:rPr")
        size = OxmlElement("w:sz")
        size.set(qn("w:val"), "12")
        rpr.append(size)
        run.append(rpr)
        text = OxmlElement("w:t")
        text.text = "1"
        run.append(text)
        field.append(run)
        paragraph._p.append(field)


def _drop_footer_page_numbers(document, body, pages: list[dict]) -> int:
    """删除恒在页底的纯数字页码段；正文里被顶到次页的孤行页码也会随之消失。"""
    from docx.oxml.ns import qn

    found, offset = _footer_page_numbers(pages)
    if not found:
        return 0
    top_keys = _top_band_keys(pages)
    values = [value for _, value, _ in found]
    children = list(body.iterchildren())

    def next_context(index: int) -> tuple[str, str]:
        for child in children[index + 1 :]:
            if child.tag == qn("w:p"):
                if child.xpath("./w:pPr/w:sectPr"):
                    return "sect", ""
                text = "".join(child.xpath(".//w:t/text()")).strip()
                if text:
                    return "text", _compact(text)
            elif child.tag == qn("w:tbl"):
                return "other", ""
            elif child.tag == qn("w:sectPr"):
                return "end", ""
        return "end", ""

    candidates: list[tuple[Any, int]] = []
    for index, child in enumerate(children):
        if child.tag != qn("w:p") or child.xpath("./w:pPr/w:sectPr"):
            continue
        if any(
            element.tag in (f"{_W}drawing", f"{_W}pict", f"{_W}object") for element in child.iter()
        ):
            continue
        text = "".join(child.xpath(".//w:t/text()")).strip()
        if not _PAGE_NUMBER.match(text):
            continue
        value = int(text)
        if value not in values:
            continue
        kind, key = next_context(index)
        if kind == "sect" or kind == "end" or (kind == "text" and key in top_keys):
            candidates.append((child, value))
    if not candidates:
        return 0
    position = 0
    removed = 0
    for value in values:
        while position < len(candidates) and candidates[position][1] != value:
            position += 1
        if position >= len(candidates):
            break
        body.remove(candidates[position][0])
        position += 1
        removed += 1
    if removed and offset == 0:
        _add_footer_page_field(document)
    return removed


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
            rotated_compacts: set[str] = set()
            for block in page.get_text("rawdict").get("blocks", []):
                if block.get("type") == 1:
                    continue
                for line in block.get("lines", []):
                    line_spans = []
                    for raw_span in line.get("spans", []):
                        span_text, span_space_flags = _span_text_and_space_flags(raw_span)
                        if not span_text:
                            continue
                        normalized_span = {
                            key: value for key, value in raw_span.items() if key != "chars"
                        }
                        normalized_span["text"] = span_text
                        normalized_span["_space_flags"] = span_space_flags
                        line_spans.append(normalized_span)
                    if not line_spans:
                        continue
                    line["spans"] = line_spans

                    # 页边竖排/旋转水印（如 arXiv 侧边编号）不是正文流：它的
                    # bbox 跨越整页，按基线排序会插进正文中间；如果被锁定成段落
                    # 前的超大间距，会把整页顶开，导致可分页数成倍膨胀。
                    direction = line.get("dir") or (1.0, 0.0)
                    if abs(float(direction[0])) < 0.9:
                        bbox = line.get("bbox") or (0.0, 0.0, 0.0, 0.0)
                        rot_text = "".join(
                            str(span.get("text") or "") for span in line.get("spans", [])
                        )
                        rot_compact = _compact(rot_text)
                        in_margin = (
                            float(bbox[0]) < width * 0.12
                            or float(bbox[2]) > width * 0.88
                            or float(bbox[1]) < height * 0.08
                            or float(bbox[3]) > height * 0.92
                        )
                        # 页边旋转文字也可能是正文/表格表头/填写说明（例如横向
                        # 表格里的竖排字段名），不能只凭方向与页边位置就删除；
                        # 仅识别明确的水印标识，防止误删正文导致字符召回下降。
                        lowered = rot_text.casefold()
                        watermark_marker = any(
                            marker in lowered
                            for marker in (
                                "arxiv",
                                "doi:",
                                "doi ",
                                "preprint",
                                "watermark",
                                "confidential",
                                "内部资料",
                                "仅供参考",
                                "禁止复制",
                                "样稿",
                                "机密",
                            )
                        )
                        if len(rot_compact) >= 8 and in_margin and watermark_marker:
                            rotated_compacts.add(rot_compact)
                        continue
                    if not _compact("".join(str(span["text"]) for span in line_spans)):
                        continue
                    origin_y = _dominant_baseline(
                        line_spans, float(line_spans[0].get("origin", (0.0, line["bbox"][1]))[1])
                    )
                    chunks.append((origin_y, float(line["bbox"][0]), line))
            chunks.sort(key=lambda item: (item[0], item[1]))
            groups: list[list[tuple[float, float, dict]]] = []
            for origin_y, x0, line in chunks:
                if groups:
                    last_y, _last_x, last_line = groups[-1][-1]
                    baseline_gap = abs(origin_y - last_y)
                    current_size = max(
                        float(span.get("size") or 10.0) for span in line.get("spans", [])
                    )
                    last_size = max(
                        float(span.get("size") or 10.0) for span in last_line.get("spans", [])
                    )
                    current_text = "".join(
                        str(span.get("text") or "") for span in line.get("spans", [])
                    )
                    last_text = "".join(
                        str(span.get("text") or "") for span in last_line.get("spans", [])
                    )
                    last_x1 = float(last_line["bbox"][2])
                    horizontal_gap = x0 - last_x1
                    # 混合字号的中文同行片段（如 10.5pt 专利段号与 12pt 正文）基线可
                    # 相差 1–2pt；英文数学论文的分式/上下标碎片也可能水平相邻，因此
                    # 额外要求中文语境和真实字号差，避免误伤公式块结构。
                    mixed_cjk_pair = _has_cjk(current_text) or _has_cjk(last_text)
                    mixed_size_pair = abs(current_size - last_size) >= 0.4
                    same_line = baseline_gap <= 0.8 or (
                        mixed_cjk_pair
                        and mixed_size_pair
                        and baseline_gap <= max(1.4, current_size * 0.14)
                        and -2.0 <= horizontal_gap <= max(18.0, current_size * 3.0)
                    )
                else:
                    same_line = False
                if groups and same_line:
                    groups[-1].append((origin_y, x0, line))
                else:
                    groups.append([(origin_y, x0, line)])
            lines: list[dict] = []
            for items in groups:
                items.sort(key=lambda item: item[1])
                spans: list[dict] = []
                space_before: list[bool] = []
                pending_space = False
                for _, _, line in items:
                    for span in line.get("spans", []):
                        span_text = str(span.get("text") or "")
                        if not span_text:
                            continue
                        spans.append(span)
                        compact_span = _compact(span_text)
                        if not compact_span:
                            # 纯空白 span（专利封面发明人之间的 U+3000）：保留其空白
                            # 状态，作用到下一个跨 span 的非空字符上。
                            if any(char.isspace() for char in span_text):
                                pending_space = True
                            continue
                        flags = span.get("_space_flags")
                        if isinstance(flags, list) and len(flags) == len(compact_span):
                            span_flags = [bool(value) for value in flags]
                        else:
                            span_flags = [False] * len(compact_span)
                        if pending_space and span_flags:
                            span_flags[0] = True
                        space_before.extend(span_flags)
                        pending_space = span_text[-1].isspace()
                text = "".join(str(span.get("text") or "") for span in spans)
                compact = _compact(text)
                if len(space_before) != len(compact):
                    space_before = _source_space_flags({"text": text, "compact": compact})
                if not compact:
                    continue
                bbox = [
                    min(float(item[2]["bbox"][0]) for item in items),
                    min(float(item[2]["bbox"][1]) for item in items),
                    max(float(item[2]["bbox"][2]) for item in items),
                    max(float(item[2]["bbox"][3]) for item in items),
                ]
                baseline = _dominant_baseline(spans, float(bbox[1]))
                size = max(float(span.get("size") or 10.0) for span in spans)
                raw = {
                    "spans": [
                        {key: value for key, value in span.items() if key != "_space_flags"}
                        for span in spans
                    ],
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
                        "space_before": space_before,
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
                    "rotated": rotated_compacts,
                    # 语言不再作为门槛：单栏英文/数学论文同样需要源行锁定；中文
                    # 多栏报纸仍由跨中线比例挡在外面。
                    "single_column": single_column,
                }
            )
    finally:
        document.close()
    return pages


_ORPHAN_MAX_CHARS = 3
_MAX_ORPHAN_SKIPS = 4


def _walk_source_match(
    compact: str,
    all_lines: list[dict],
    page: int,
    index: int,
    position: int,
    skipped: int,
    consumed: list[int],
    failed: set[tuple[int, int, int]],
) -> bool:
    if position == len(compact):
        return True
    if index >= len(all_lines):
        return False
    line = all_lines[index]
    if line["page"] != page:
        return False
    state = (index, position, skipped)
    if state in failed:
        return False
    piece = line["compact"]
    if compact.startswith(piece, position):
        consumed.append(index)
        if _walk_source_match(
            compact, all_lines, page, index + 1, position + len(piece), skipped, consumed, failed
        ):
            return True
        consumed.pop()
    if len(piece) <= _ORPHAN_MAX_CHARS and skipped < _MAX_ORPHAN_SKIPS:
        if _walk_source_match(
            compact, all_lines, page, index + 1, position, skipped + 1, consumed, failed
        ):
            return True
    failed.add(state)
    return False


def _match_source_lines(
    compact: str, all_lines: list[dict], cursor: int
) -> tuple[list[dict], int] | None:
    """在源行序列中匹配一个段落，允许跳过极短的孤立公式碎片。

    pdf2docx 会丢掉分式分子/根号等极小片段（例如 ``1/2`` 只留下 ``2``），
    若仍要求源行拼接与段落文本逐字相等，整段会被跳过，前一段的垂直误差
    会累积到页面后续所有行（实测单页偏移 30–90pt）。这里只允许跳过
    长度 ≤3 的短源行、同一页内最多 4 行；正文行必须按顺序逐字消费。
    """
    count = len(all_lines)
    if cursor >= count:
        return None
    cursor_page = all_lines[cursor]["page"]
    # 只向前看一小段：参考文献里的重复 DOI/标题会把游标直接甩到文末，
    # 后续公式段与正文段全部失配，整篇分页跟着漂移。
    for start in range(cursor, min(count, cursor + 160)):
        if all_lines[start]["page"] - cursor_page > 2:
            break
        first = all_lines[start]["compact"]
        if not compact.startswith(first):
            continue
        page = all_lines[start]["page"]
        consumed: list[int] = []
        failed: set[tuple[int, int, int]] = set()
        if _walk_source_match(compact, all_lines, page, start, 0, 0, consumed, failed):
            return [all_lines[index] for index in consumed], consumed[-1] + 1
    return None


def _bigrams(text: str) -> set[str]:
    if len(text) < 2:
        return set()
    return {text[index : index + 2] for index in range(len(text) - 1)}


def _approx_match_omml(
    compact: str, all_lines: list[dict], cursor: int
) -> tuple[list[dict], int] | None:
    """OMML 可见文本与源行常有符号映射差异，按 bigram 覆盖率就近匹配。"""
    if len(compact) < 4:
        return None
    wanted = _bigrams(compact)
    if not wanted:
        return None
    best: tuple[float, int, list[dict], int] | None = None
    if cursor >= len(all_lines):
        return None
    cursor_page = all_lines[cursor]["page"]
    limit = min(len(all_lines), cursor + 60)
    for start in range(cursor, limit):
        if all_lines[start]["page"] - cursor_page > 2:
            break
        page = all_lines[start]["page"]
        combined = ""
        lines: list[dict] = []
        for end in range(start, min(len(all_lines), start + 12)):
            line = all_lines[end]
            if line["page"] != page:
                break
            lines.append(line)
            combined += line["compact"]
            if len(combined) > len(compact) * 2.5 + 20:
                break
            if len(combined) < len(compact) * 0.45:
                continue
            got = _bigrams(combined)
            coverage = len(wanted & got) / len(wanted)
            if coverage < 0.55:
                continue
            ratio = len(combined) / max(1, len(compact))
            if ratio > 3.5:
                continue
            score = coverage - max(0.0, ratio - 1.35) * 0.15
            if best is None or score > best[0]:
                best = (score, end - start, list(lines), end + 1)
    if best is None:
        return None
    return best[2], best[3]


def _insert_source_spaces(runs: list[tuple[Any, str]], lines: list[dict]) -> list[tuple[Any, str]]:
    """按源行原始空白给段落补缺失空格（只增不减，保持 run 格式）。

    spaces pass 以「段落紧凑文本在主文本流中唯一命中」为门槛；一旦段落里
    少了分式分子之类的极小片段，唯一命中失败，整段英文空格都不会恢复。
    这里已经在源行层面完成匹配，按对应源行文字重建每个词前的空格即可。
    """
    flags: list[bool] = []
    for line in lines:
        flags.extend(_source_space_flags(line))
    if len(flags) != sum(1 for _, text in runs for char in text if not char.isspace()):
        return runs
    updated: list[tuple[Any, str]] = []
    cursor = 0
    last_space = True
    for element, text in runs:
        pieces: list[str] = []
        for char in text:
            if char.isspace():
                pieces.append(char)
                last_space = True
                continue
            if flags[cursor] and not last_space:
                pieces.append(" ")
            pieces.append(char)
            last_space = False
            cursor += 1
        updated.append((element, "".join(pieces)))
    return updated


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
    body_left = min(line["x"] for line in lines)
    groups: list[list[dict]] = [[lines[0]]]
    for previous, current in zip(lines, lines[1:], strict=False):
        gap = current["by"] - previous["by"]
        # 源 PDF 的多个独立段落被 pdf2docx 合成了一段（专利权利要求里每个
        # 子项都以 21.3pt 首行缩进起行、续行回左边界）。<w:br/> 只换行不会重置
        # Word 首行缩进，整组会全部回到左边界；这里在明显的缩进行起点重新切段，
        # 让每组各自按 first_x - min_x 还原首行缩进。
        indent_start = current["x"] - body_left > max(6.0, current["size"] * 0.5)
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
            or indent_start
        ):
            groups.append([current])
        else:
            groups[-1].append(current)
    return groups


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
    rotated_compacts = {text for page in pages for text in page.get("rotated", set())}
    prepass_changed = _sync_equal_table_grids(body)
    if _restore_wide_cjk_spaces(body):
        prepass_changed = True
    if _normalize_header_page_numbers(body):
        prepass_changed = True
    if _unwrap_spurious_label_tables(body, all_lines):
        prepass_changed = True
    if _drop_footer_page_numbers(document, body, pages):
        prepass_changed = True
    if rotated_compacts:
        for paragraph in list(body.iterchildren(qn("w:p"))):
            if paragraph.getparent() is not body:
                continue
            if _strip_rotated_margin_text(paragraph, rotated_compacts):
                prepass_changed = True
    # 封面型（≥3 张前置表 + tab 拼接跨字号段落）沿用原有严格路径；其余单栏中文
    # 页面启用通用路径（允许处理 pdf2docx 已写出的普通换行，并在页首对齐基线）。
    cover_gate = _leading_table_count(body) >= 3 and _has_size_merged_tab_paragraph(body, all_lines)
    first_page_lines = pages[0].get("lines") if pages else []
    if (
        (cover_gate or _leading_table_count(body) >= 1)
        and first_page_lines
        and len(first_page_lines) <= 80
    ):
        # 封面页常因左侧申请号/右侧公布号被栏检测判为非单栏，但顶层段落仍按
        # 自上而下顺序对应源行；并入封面行后发明名称、地址、代理机构等窄栏段落
        # 才能按源缩进/右缩进重排，避免标题被旧右缩进折行把摘要表整体顶下。
        first_page_number = pages[0]["page"]
        all_lines = list(first_page_lines) + [
            line for line in all_lines if line["page"] != first_page_number
        ]
    # pdf2docx 在封面发明名称等窄栏段落里会写普通 <w:br/>；允许拆开后仍能按源行
    # 重写，避免标题被 pdf2docx 的过宽右缩进折成两行把摘要表整体顶下 16pt。
    allow_breaks = True
    if not cover_gate:
        if _drop_adjacent_duplicate_paragraphs(body):
            prepass_changed = True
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
        if _is_toc_entry(paragraph):
            previous_line = None
            previous_line_tw = None
            continue
        runs = _paragraph_runs(paragraph, allow_breaks=allow_breaks)
        if runs is None:
            if any(element.tag in (f"{_M}oMath", f"{_M}oMathPara") for element in paragraph.iter()):
                visible = _visible_text_with_math(paragraph)
                visible_compact = _compact(visible)
                if len(visible_compact) >= 4:
                    omml_match = _match_source_lines(visible_compact, all_lines, cursor)
                    if omml_match is None:
                        omml_match = _approx_match_omml(visible_compact, all_lines, cursor)
                    if omml_match is not None:
                        omml_lines, next_cursor = omml_match
                        _layout_omml_paragraph(
                            paragraph,
                            omml_lines,
                            previous_line=previous_line,
                            previous_line_tw=previous_line_tw,
                        )
                        previous_line = omml_lines[-1]
                        previous_line_tw = None
                        cursor = next_cursor
                        changed += 1
                        continue
            drawing_match = _drawing_text_line(paragraph, all_lines, cursor)
            if drawing_match is not None:
                line_index, line = drawing_match
                prev_tw = _adjust_paragraph_position(paragraph, line, previous_line)
                previous_line = line
                previous_line_tw = prev_tw
                cursor = line_index + 1
                changed += 1
                continue
            if not cover_gate:
                _relax_constrained_indent(paragraph)
            previous_line = None
            previous_line_tw = None
            continue
        # 只数段落里真正用于定位的 w:r/w:tab；pPr/w:tabs 里的制表位定义不算，
        # 否则带两个缩进 tab 的普通段也会被误判成多列表格段而整段跳过。
        text = paragraph.text
        internal_tabs = 0
        seen_content = False
        for char in text:
            if char == "\t":
                if seen_content:
                    internal_tabs += 1
            elif not char.isspace():
                seen_content = True
        repeated_label_tabs = _is_repeated_label_tab_sequence(text)
        tab_cells = [part.strip() for part in "".join(text for _, text in runs).split("\t")]
        table_like_tabs = (
            len(tab_cells) >= 3
            and all(0 < len(cell) <= 20 for cell in tab_cells)
            and len(_compact("".join(text for _, text in runs))) <= 60
        )
        if (
            not cover_gate
            and not repeated_label_tabs
            and (len(paragraph.xpath("./w:r/w:tab")) >= 4 or internal_tabs >= 2)
            and table_like_tabs
            and "\n" not in text
        ):
            # 单行多列表格段用多枚 w:tab 定位各列；流式重写会丢掉 tab 停靠位，
            # 导致长行自动折成多行、把整页顶开。含换行的正文段/段首 1–2 个
            # 缩进 tab 仍正常参与锁行。多个专利段号 Tab 合并的长正文不属于表格行。
            _relax_constrained_indent(paragraph)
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
            if not cover_gate:
                _relax_constrained_indent(paragraph)
            previous_line = None
            previous_line_tw = None
            continue
        # 在源行序列中寻找连续、唯一、同页的匹配；允许跳过 pdf2docx 丢失的
        # 极小公式碎片（分式分子/根号等），避免整段被跳过后的页内垂直漂移。
        matched = _match_source_lines(compact, all_lines, cursor)
        if matched is None:
            if not cover_gate:
                _relax_constrained_indent(paragraph)
            previous_line = None
            previous_line_tw = None
            continue
        lines, next_cursor = matched
        runs = _insert_source_spaces(runs, lines)

        # 原 run 字符区间与源行字符区间一一对应
        char_positions: list[int] = []
        offset = 0
        for _, text in runs:
            for char in text:
                if not char.isspace():
                    char_positions.append(offset)
                offset += 1
        if len(char_positions) != len(compact):
            if not cover_gate:
                _relax_constrained_indent(paragraph)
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
            tracking, _ = _line_compensation(line["raw"], exclude_gaps=True)
            tracking += _wide_space_tracking_delta(line, finish - begin)
            tracking_values.append(int(tracking))
            position += length
        if not valid:
            if not cover_gate:
                _relax_constrained_indent(paragraph)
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
        anchor_previous = previous_line
        if anchor_previous is None:
            # 前一个 docx 段若是带图/复杂结构而被跳过，previous_line 会被清空，
            # 当前段于是沿用 pdf2docx 的绝对 before（如封面 doi 段 40.9pt），
            # 把后续正文/TOC 整体顶下去。这里回退到源行序列里紧邻的同页前一行，
            # 仅在间距 <=160pt 时按源行基线差重建段前距；跨页首行仍保留原值。
            start_index = next_cursor - len(lines)
            if start_index > 0:
                prior_source = all_lines[start_index - 1]
                first_line = lines[0]
                gap = first_line["by"] - prior_source["by"]
                if prior_source["page"] == first_line["page"] and 0 < gap <= 160.0:
                    prior_page = pages[prior_source["page"]]
                    prior_height = float(prior_page.get("height") or 0.0)
                    margin_band = prior_height > 0 and (
                        prior_source["by"] < prior_height * 0.08
                        or prior_source["by"] > prior_height * 0.92
                    )
                    # 页眉/页脚行不是正文流的前一段；拿它当 anchor 会把节首正文按到
                    # 页眉基线重算 w:before（例如专利页眉 50.4pt、正文 73.7pt 会被
                    # 算成 +5.5pt，整页下沉约 1.8–3pt）。保留 pdf2docx 已写好的页首
                    # 留白，避免整页纵向偏移。
                    if not margin_band:
                        anchor_previous = prior_source
        left_margin, top_margin = section_left.get(paragraph, (0.0, 0.0))
        _rewrite_paragraph(
            paragraph,
            runs,
            lines,
            groups,
            line_ranges,
            tracking_values,
            previous_line=anchor_previous,
            previous_line_tw=previous_line_tw,
            section_left_margin=left_margin,
        )
        if (
            (not cover_gate or first["page"] > 0)
            and first["page_index"] <= 2
            and not leading_objects
        ):
            _align_page_top(paragraph, first, top_margin)
        previous_line = lines[-1]
        previous_line_tw = None
        cursor = next_cursor
        changed += 1

    section_removed = 0
    for _ in range(6):
        # 同一轮里先删掉 continuous 分节后，原先被它挡住查询的相邻
        # nextPage 分节才可能确认前后同页；反复清理到稳定，避免残留空段分节。
        removed_now = _drop_spurious_section_breaks(body, pages, all_lines)
        section_removed += removed_now
        if removed_now == 0:
            break
    if changed or prepass_changed or section_removed:
        _shrink_cover_tables(body, pages)
        commit_docx(document, docx_path, owned=owned)
    return changed
