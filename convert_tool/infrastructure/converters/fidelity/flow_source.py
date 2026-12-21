"""流式源行抽取：PDF 文本碎片合并成逻辑源行、页码迁页脚与空白标记。

从 ``flow_lines`` 拆出；对外仍由该模块门面 re-export。"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Any

from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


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
