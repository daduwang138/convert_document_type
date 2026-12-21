"""pdf → docx 之后的阅读顺序与图片位置修复。

pdf2docx 对两类版面会「排版跑」：
* 双栏：把同一 y 行的左右栏文字合并成一个段落，阅读顺序变成「左1右1左2右2」；
* 浮动图：把图片统一推到正文末尾，丢失图文环绕的相对位置。

这里只在**安全条件**下修复（纯文本双栏 / 单图 + 文本），有表格、多图等复杂
结构时跳过，避免误伤。修复依据来自源 PDF 的坐标与 `reading_order.order_blocks`。

各修复 pass 已按职责拆到同包 ``fidelity/docx_*.py``；本模块保留阅读顺序修复，
并作为旧导入路径的门面显式 re-export 全部符号（含测试引用的私有函数）。
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from .docx_session import commit_docx as commit_docx
from .docx_session import load_docx as load_docx
from .fidelity.docx_figures import _CAPTION_RE as _CAPTION_RE
from .fidelity.docx_figures import _figure_block_placed as _figure_block_placed
from .fidelity.docx_figures import _figures_form_one_group as _figures_form_one_group
from .fidelity.docx_figures import _first_section_elements as _first_section_elements
from .fidelity.docx_figures import _group_image_paragraphs as _group_image_paragraphs
from .fidelity.docx_figures import _norm_text as _norm_text
from .fidelity.docx_figures import _paragraph_positions as _paragraph_positions
from .fidelity.docx_figures import _paragraph_text as _paragraph_text
from .fidelity.docx_figures import _pdf_figure_contexts as _pdf_figure_contexts
from .fidelity.docx_figures import _pdf_image_overlap as _pdf_image_overlap
from .fidelity.docx_figures import _restore_figure_with_caption as _restore_figure_with_caption
from .fidelity.docx_figures import _restore_figures_with_caption as _restore_figures_with_caption
from .fidelity.docx_figures import _restore_multi_image as _restore_multi_image
from .fidelity.docx_figures import _restore_single_image_legacy as _restore_single_image_legacy
from .fidelity.docx_figures import restore_image_position as restore_image_position
from .fidelity.docx_formula_fixed import _FIXED_FORMULA_MAX_CHARS as _FIXED_FORMULA_MAX_CHARS
from .fidelity.docx_formula_fixed import _FIXED_FORMULA_PROSE as _FIXED_FORMULA_PROSE
from .fidelity.docx_formula_fixed import _FIXED_FORMULA_SOURCE_PROSE as _FIXED_FORMULA_SOURCE_PROSE
from .fidelity.docx_formula_fixed import _SCRIPT_BASE_RE as _SCRIPT_BASE_RE
from .fidelity.docx_formula_fixed import (
    _block_overlapping_line_spans as _block_overlapping_line_spans,
)
from .fidelity.docx_formula_fixed import _compact_formula_key as _compact_formula_key
from .fidelity.docx_formula_fixed import _fixed_formula_candidate as _fixed_formula_candidate
from .fidelity.docx_formula_fixed import _fixed_formula_shape_ok as _fixed_formula_shape_ok
from .fidelity.docx_formula_fixed import _fixed_inline_fragment_ok as _fixed_inline_fragment_ok
from .fidelity.docx_formula_fixed import (
    _fixed_paragraph_with_scripts as _fixed_paragraph_with_scripts,
)
from .fidelity.docx_formula_fixed import _fixed_span_with_scripts as _fixed_span_with_scripts
from .fidelity.docx_formula_fixed import (
    _fragment_has_unmasked_prose_word as _fragment_has_unmasked_prose_word,
)
from .fidelity.docx_formula_fixed import _paragraph_math_font_ratio as _paragraph_math_font_ratio
from .fidelity.docx_formula_fixed import _pdf_formula_line_evidence as _pdf_formula_line_evidence
from .fidelity.docx_formula_fixed import _pdf_formula_line_keys as _pdf_formula_line_keys
from .fidelity.docx_formula_fixed import _plain_fixed_text_runs_only as _plain_fixed_text_runs_only
from .fidelity.docx_formula_fixed import (
    _rewrite_fixed_paragraph_with_inline_formulas as _rewrite_fixed_paragraph_with_inline_formulas,
)
from .fidelity.docx_formula_fixed import _run_script_kind as _run_script_kind
from .fidelity.docx_formula_fixed import _scripted_tokens_text as _scripted_tokens_text
from .fidelity.docx_formula_fixed import (
    restore_formulas_fixed_layout as restore_formulas_fixed_layout,
)
from .fidelity.docx_formula_ocr import _FORMULA_OCR_COMMAND as _FORMULA_OCR_COMMAND
from .fidelity.docx_formula_ocr import _FORMULA_OCR_COVERAGE as _FORMULA_OCR_COVERAGE
from .fidelity.docx_formula_ocr import _FORMULA_OCR_LIMIT as _FORMULA_OCR_LIMIT
from .fidelity.docx_formula_ocr import _FORMULA_OCR_MAX_EXTRA_CHARS as _FORMULA_OCR_MAX_EXTRA_CHARS
from .fidelity.docx_formula_ocr import _FORMULA_OCR_MAX_GROWTH as _FORMULA_OCR_MAX_GROWTH
from .fidelity.docx_formula_ocr import _FORMULA_OCR_MIN_SIGNATURE as _FORMULA_OCR_MIN_SIGNATURE
from .fidelity.docx_formula_ocr import _FORMULA_OCR_PADDING as _FORMULA_OCR_PADDING
from .fidelity.docx_formula_ocr import _FORMULA_OCR_ZOOM as _FORMULA_OCR_ZOOM
from .fidelity.docx_formula_ocr import _INLINE_MIN_COMPACT as _INLINE_MIN_COMPACT
from .fidelity.docx_formula_ocr import _M_OMATH as _M_OMATH
from .fidelity.docx_formula_ocr import _SOURCE_ARROWS as _SOURCE_ARROWS
from .fidelity.docx_formula_ocr import _compact_offsets as _compact_offsets
from .fidelity.docx_formula_ocr import _inline_formula_spans as _inline_formula_spans
from .fidelity.docx_formula_ocr import _normalize_recognized_latex as _normalize_recognized_latex
from .fidelity.docx_formula_ocr import _ocr_entry_latex as _ocr_entry_latex
from .fidelity.docx_formula_ocr import _ocr_latex_acceptable as _ocr_latex_acceptable
from .fidelity.docx_formula_ocr import _pdf_formula_lines as _pdf_formula_lines
from .fidelity.docx_formula_ocr import _render_formula_crop as _render_formula_crop
from .fidelity.docx_formula_ocr import restore_formulas_ocr as restore_formulas_ocr
from .fidelity.docx_formula_text import _INLINE_ALLOWED_PUNCT as _INLINE_ALLOWED_PUNCT
from .fidelity.docx_formula_text import _INLINE_MATH_OPERATOR as _INLINE_MATH_OPERATOR
from .fidelity.docx_formula_text import _INLINE_MATH_SYMBOLS as _INLINE_MATH_SYMBOLS
from .fidelity.docx_formula_text import _INLINE_MATH_WORDS as _INLINE_MATH_WORDS
from .fidelity.docx_formula_text import _INLINE_PROSE_REJECT_WORDS as _INLINE_PROSE_REJECT_WORDS
from .fidelity.docx_formula_text import _INLINE_PROSE_WORD_RE as _INLINE_PROSE_WORD_RE
from .fidelity.docx_formula_text import _INLINE_SUPER_SUB as _INLINE_SUPER_SUB
from .fidelity.docx_formula_text import _M_TEXT as _M_TEXT
from .fidelity.docx_formula_text import _MATH_WORDS as _MATH_WORDS
from .fidelity.docx_formula_text import _PROSE_WORD as _PROSE_WORD
from .fidelity.docx_formula_text import _SHORT_PROSE_FILLERS as _SHORT_PROSE_FILLERS
from .fidelity.docx_formula_text import _all_document_paragraphs as _all_document_paragraphs
from .fidelity.docx_formula_text import _bigram_coverage as _bigram_coverage
from .fidelity.docx_formula_text import _bigrams as _bigrams
from .fidelity.docx_formula_text import _formula_signature as _formula_signature
from .fidelity.docx_formula_text import _has_prose_words as _has_prose_words
from .fidelity.docx_formula_text import _inline_math_spans as _inline_math_spans
from .fidelity.docx_formula_text import _is_inline_math_token as _is_inline_math_token
from .fidelity.docx_formula_text import _is_plain_run_paragraph as _is_plain_run_paragraph
from .fidelity.docx_formula_text import _looks_like_prose as _looks_like_prose
from .fidelity.docx_formula_text import (
    _rewrite_paragraph_with_formulas as _rewrite_paragraph_with_formulas,
)
from .fidelity.docx_formula_text import _visible_omml_text as _visible_omml_text
from .fidelity.docx_formula_text import restore_formulas as restore_formulas
from .fidelity.docx_tables import _HEADER_BAD_MARKS as _HEADER_BAD_MARKS
from .fidelity.docx_tables import _HEADER_GROUP_MAX_CHARS as _HEADER_GROUP_MAX_CHARS
from .fidelity.docx_tables import _HEADER_GROUP_MIN_SAME_ROWS as _HEADER_GROUP_MIN_SAME_ROWS
from .fidelity.docx_tables import _HEADER_MAX_CELL_CHARS as _HEADER_MAX_CELL_CHARS
from .fidelity.docx_tables import _HEADER_MAX_LEVELS as _HEADER_MAX_LEVELS
from .fidelity.docx_tables import _HEADER_MIN_SAME_ROWS as _HEADER_MIN_SAME_ROWS
from .fidelity.docx_tables import _PAGE_FURNITURE as _PAGE_FURNITURE
from .fidelity.docx_tables import _TR_HEADER_BEFORE as _TR_HEADER_BEFORE
from .fidelity.docx_tables import _apply_horizontal_merge as _apply_horizontal_merge
from .fidelity.docx_tables import _between_is_page_furniture as _between_is_page_furniture
from .fidelity.docx_tables import _build_row as _build_row
from .fidelity.docx_tables import _cell_text as _cell_text
from .fidelity.docx_tables import _content_chars as _content_chars
from .fidelity.docx_tables import _continuation_geometry_matches as _continuation_geometry_matches
from .fidelity.docx_tables import _expand_grid as _expand_grid
from .fidelity.docx_tables import _header_cell_ok as _header_cell_ok
from .fidelity.docx_tables import _insert_header_flag as _insert_header_flag
from .fidelity.docx_tables import _is_page_section_break as _is_page_section_break
from .fidelity.docx_tables import _leading_header_rows as _leading_header_rows
from .fidelity.docx_tables import _looks_like_column_header as _looks_like_column_header
from .fidelity.docx_tables import _looks_like_group_band as _looks_like_group_band
from .fidelity.docx_tables import _mark_repeated_header as _mark_repeated_header
from .fidelity.docx_tables import _matrix_covers_row as _matrix_covers_row
from .fidelity.docx_tables import _merge_expanded_cells as _merge_expanded_cells
from .fidelity.docx_tables import _prepend_header_rows as _prepend_header_rows
from .fidelity.docx_tables import _replace_degenerate_row as _replace_degenerate_row
from .fidelity.docx_tables import _rescale_spans as _rescale_spans
from .fidelity.docx_tables import _restore_table as _restore_table
from .fidelity.docx_tables import _row_grid_spans as _row_grid_spans
from .fidelity.docx_tables import _row_is_degenerate as _row_is_degenerate
from .fidelity.docx_tables import _row_matches_header as _row_matches_header
from .fidelity.docx_tables import _row_text_signature as _row_text_signature
from .fidelity.docx_tables import _same_table_grid as _same_table_grid
from .fidelity.docx_tables import _table_grid_widths as _table_grid_widths
from .fidelity.docx_tables import restore_degenerate_tables as restore_degenerate_tables
from .fidelity.docx_tables import restore_merged_columns as restore_merged_columns
from .fidelity.docx_tables import restore_repeated_table_headers as restore_repeated_table_headers
from .fidelity.docx_titles import _TITLE_MAX_CHARS as _TITLE_MAX_CHARS
from .fidelity.docx_titles import _TITLE_MIN_PT as _TITLE_MIN_PT
from .fidelity.docx_titles import _TITLE_RATIO as _TITLE_RATIO
from .fidelity.docx_titles import _consecutive_groups as _consecutive_groups
from .fidelity.docx_titles import _remove_leading_tabs as _remove_leading_tabs
from .fidelity.docx_titles import _run_font_size as _run_font_size
from .fidelity.docx_titles import _run_text as _run_text
from .fidelity.docx_titles import _set_alignment as _set_alignment
from .fidelity.docx_titles import _split_title_runs as _split_title_runs
from .fidelity.docx_titles import _weighted_median_size as _weighted_median_size
from .fidelity.docx_titles import restore_title_center as restore_title_center
from .xml_text import xml_safe as xml_safe

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查
    from docx.document import Document as DocumentObject


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _pdf_lines(source: Path):
    """用阅读顺序模块取源 PDF 的有序文本行（仅第一页）。"""
    import pymupdf

    from .reading_order import order_blocks
    from .source_cache import active_cache_for

    cache = active_cache_for(source)
    if cache is not None:
        if cache.page_count == 0:
            return []
        page_blocks = cache.page_dict(0)["blocks"]
    else:
        document = pymupdf.open(str(source))
        try:
            if not document:
                return []
            page_blocks = document[0].get_text("dict")["blocks"]
        finally:
            document.close()
    blocks = []
    for block in page_blocks:
        for line in block.get("lines", []):
            text = "".join(span["text"] for span in line["spans"]).strip()
            if text:
                blocks.append({"bbox": line["bbox"], "text": text, "type": 0})
    return [str(item["text"]) for item in order_blocks(blocks)]


def restore_reading_order(docx_path: Path | DocumentObject, source_pdf: Path) -> int:
    """按源 PDF 阅读顺序重排纯文本双栏 DOCX，返回重排段落数。

    仅在 DOCX 无表格、无图片且源 PDF 行序与当前段落序不同时生效。
    `docx_path` 可以是路径，也可以是 FidelityChain 共享的已打开 Document。
    """
    try:
        import docx  # noqa: F401 - 确认依赖存在
    except ImportError:  # pragma: no cover - 可选依赖
        return 0

    expected = _pdf_lines(source_pdf)
    if len(expected) < 4:
        return 0
    document, owned = load_docx(docx_path)
    if document.tables or document.inline_shapes:
        return 0
    paragraphs = [paragraph for paragraph in document.paragraphs if paragraph.text.strip()]
    current = [paragraph.text.strip() for paragraph in paragraphs]
    if current == expected:
        return 0

    # 拆分合并段落：把每个 DOCX 段落拆解为若干个源 PDF 行（按出现顺序）。
    rebuilt: list[str] = []
    for text in current:
        pieces = [line for line in expected if line in text]
        if pieces:
            # 按在段落中的位置排序，避免长行包含短行时顺序错乱。
            pieces.sort(key=lambda line: text.index(line))
            remainder = text
            for piece in pieces:
                remainder = remainder.replace(piece, "", 1).strip()
            if remainder and remainder not in pieces:
                pieces.append(remainder)
            rebuilt.extend(pieces)
        else:
            rebuilt.append(text)
    if sorted(rebuilt) != sorted(expected):
        return 0  # 内容对不上，放弃重排以免丢字
    ordered = [line for line in expected if line in rebuilt]
    if len(ordered) != len(expected):
        return 0
    # 重写段落文本：复用原段落节点，逐段替换其 run。
    for paragraph in paragraphs:
        parent = paragraph._p.getparent()
        if parent is not None:
            parent.remove(paragraph._p)
    body = document.element.body
    for index, text in enumerate(ordered):
        if index < len(paragraphs):
            node = paragraphs[index]._p
            node.tail = None
            for run in node.findall(f"{_W}r"):
                node.remove(run)
            from docx.oxml import OxmlElement

            run = OxmlElement("w:r")
            t = OxmlElement("w:t")
            t.text = xml_safe(text)
            run.append(t)
            node.append(run)
            body.insert(index, node)
        else:
            from docx.oxml import OxmlElement

            node = OxmlElement("w:p")
            run = OxmlElement("w:r")
            t = OxmlElement("w:t")
            t.text = xml_safe(text)
            run.append(t)
            node.append(run)
            body.insert(index, node)
    commit_docx(document, docx_path, owned=owned)
    return len(ordered)
