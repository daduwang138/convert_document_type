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

实现按职责拆到同包 ``flow_source`` / ``flow_match`` / ``flow_paragraph`` /
``flow_body`` / ``flow_tables``；本模块保留 ``restore_flow_lines`` 编排，
并作为旧导入路径的门面显式 re-export 全部符号（含测试引用的私有函数）。
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from .flow_body import _MATH_CHARS as _MATH_CHARS
from .flow_body import _align_page_top as _align_page_top
from .flow_body import _drop_adjacent_duplicate_paragraphs as _drop_adjacent_duplicate_paragraphs
from .flow_body import _drop_spurious_section_breaks as _drop_spurious_section_breaks
from .flow_body import _is_math_heavy_lines as _is_math_heavy_lines
from .flow_body import _page_has_leading_objects as _page_has_leading_objects
from .flow_body import _relax_constrained_indent as _relax_constrained_indent
from .flow_body import _restore_wide_cjk_spaces as _restore_wide_cjk_spaces
from .flow_body import _section_margins as _section_margins
from .flow_body import _strip_rotated_margin_text as _strip_rotated_margin_text
from .flow_match import _MAX_ORPHAN_SKIPS as _MAX_ORPHAN_SKIPS
from .flow_match import _ORPHAN_MAX_CHARS as _ORPHAN_MAX_CHARS
from .flow_match import _approx_match_omml as _approx_match_omml
from .flow_match import _bigrams as _bigrams
from .flow_match import _group_lines as _group_lines
from .flow_match import _insert_source_spaces as _insert_source_spaces
from .flow_match import _match_source_lines as _match_source_lines
from .flow_match import _walk_source_match as _walk_source_match
from .flow_paragraph import _M as _M
from .flow_paragraph import _MARGIN_X as _MARGIN_X
from .flow_paragraph import _SKIP_TAGS as _SKIP_TAGS
from .flow_paragraph import _XML_SPACE as _XML_SPACE
from .flow_paragraph import _adjust_paragraph_position as _adjust_paragraph_position
from .flow_paragraph import _drawing_text_line as _drawing_text_line
from .flow_paragraph import _ensure_source_gap_tab_stops as _ensure_source_gap_tab_stops
from .flow_paragraph import _flush_text_buffer as _flush_text_buffer
from .flow_paragraph import _has_structure_risk as _has_structure_risk
from .flow_paragraph import _is_toc_entry as _is_toc_entry
from .flow_paragraph import _layout_omml_paragraph as _layout_omml_paragraph
from .flow_paragraph import _line_segments as _line_segments
from .flow_paragraph import _paragraph_runs as _paragraph_runs
from .flow_paragraph import _rewrite_paragraph as _rewrite_paragraph
from .flow_paragraph import _run_with_text as _run_with_text
from .flow_paragraph import _set_attr as _set_attr
from .flow_paragraph import _tab_run as _tab_run
from .flow_paragraph import _visible_text_with_math as _visible_text_with_math
from .flow_paragraph import _wide_space_tracking_delta as _wide_space_tracking_delta
from .flow_source import _LABEL_TAB_GROUP as _LABEL_TAB_GROUP
from .flow_source import _PAGE_NUMBER as _PAGE_NUMBER
from .flow_source import _add_footer_page_field as _add_footer_page_field
from .flow_source import _ascii_code_char as _ascii_code_char
from .flow_source import _compact as _compact
from .flow_source import _dominant_baseline as _dominant_baseline
from .flow_source import _drop_footer_page_numbers as _drop_footer_page_numbers
from .flow_source import _filter_existing_spaces as _filter_existing_spaces
from .flow_source import _footer_page_numbers as _footer_page_numbers
from .flow_source import _has_cjk as _has_cjk
from .flow_source import _is_repeated_label_tab_sequence as _is_repeated_label_tab_sequence
from .flow_source import _source_gap_offsets as _source_gap_offsets
from .flow_source import _source_gap_positions as _source_gap_positions
from .flow_source import _source_pages as _source_pages
from .flow_source import _source_space_flags as _source_space_flags
from .flow_source import _span_text_and_space_flags as _span_text_and_space_flags
from .flow_source import _top_band_keys as _top_band_keys
from .flow_tables import _has_size_merged_tab_paragraph as _has_size_merged_tab_paragraph
from .flow_tables import _leading_table_count as _leading_table_count
from .flow_tables import _normalize_header_page_numbers as _normalize_header_page_numbers
from .flow_tables import _shrink_cover_tables as _shrink_cover_tables
from .flow_tables import _sync_equal_table_grids as _sync_equal_table_grids
from .flow_tables import _unwrap_spurious_label_tables as _unwrap_spurious_label_tables

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查
    from docx.document import Document as DocumentObject


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _apply_prepasses(document, body, pages: list[dict], all_lines: list[dict]):
    """执行锁行前的保守预处理，返回 (prepass_changed, cover_gate, 合并后的源行)。"""
    from docx.oxml.ns import qn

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
    if not cover_gate and _drop_adjacent_duplicate_paragraphs(body):
        prepass_changed = True
    return prepass_changed, cover_gate, all_lines


def restore_flow_lines(docx_path: Path | DocumentObject, source_pdf: Path) -> int:
    """按源 PDF 行锁住流式 DOCX 的段落换行与缩进，返回改写的段落数。"""
    from docx.oxml.ns import qn

    from ..docx_session import commit_docx, load_docx
    from ..pdf_fixed_layout import line_compensation

    pages = _source_pages(Path(source_pdf))
    all_lines: list[dict] = []
    for page in pages:
        if page["single_column"]:
            all_lines.extend(page["lines"])
    if not all_lines:
        return 0

    document, owned = load_docx(docx_path)
    body = document.element.body
    prepass_changed, cover_gate, all_lines = _apply_prepasses(document, body, pages, all_lines)
    # pdf2docx 在封面发明名称等窄栏段落里会写普通 <w:br/>；允许拆开后仍能按源行
    # 重写，避免标题被 pdf2docx 的过宽右缩进折成两行把摘要表整体顶下 16pt。
    allow_breaks = True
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
            tracking, _ = line_compensation(line["raw"], exclude_gaps=True)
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
                previous_paragraph = None
            else:
                previous_paragraph = paragraph.getprevious()
            scanned = 0
            while (
                previous_paragraph is not None
                and previous_paragraph.tag == qn("w:p")
                and scanned < 8
            ):
                scanned += 1
                if previous_paragraph.xpath("./w:pPr/w:sectPr"):
                    break
                prev_text = "".join(previous_paragraph.xpath(".//w:t/text()")).strip()
                if prev_text:
                    break
                if any(
                    element.tag in (qn("w:drawing"), qn("w:pict"))
                    for element in previous_paragraph.iter()
                ):
                    # 保留图形元素所在段落，继续越过它清理纯空段
                    previous_paragraph = previous_paragraph.getprevious()
                    continue
                to_remove = previous_paragraph
                previous_paragraph = previous_paragraph.getprevious()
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
