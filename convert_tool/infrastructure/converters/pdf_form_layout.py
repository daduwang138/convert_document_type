"""PDF 票据/表单按坐标重建 DOCX（对齐 WPS / 数科 Suwell 的绝对定位做法）。

pdf2docx 是「文本流重排」：先猜版面块，再按阅读顺序写段落，表格靠框线切分。
电子发票这类**表单型页面**因此必然走样——明细表内部没有竖线，整块内容会被塞进
一个横跨全行的单元格；合并单元格被展开成重复列；监制章被切成碎片。

WPS / Suwell 的「几乎无损」不是更强的重排算法，而是**放弃重排、按坐标重建**：

1. 用矢量框线把页面切成「带」（band = 一个逻辑子表）；
2. 带内用文本坐标切行、切列，得到单元格矩阵；
3. 单元格直接写成 Word 表格，列宽 / 行高 / 边框颜色与粗细全部取自 PDF 坐标；
4. 文字用「段前距 + 左缩进 + 制表位」放回单元格内的原位置，字体、字号、颜色照抄；
5. 图片与矢量图形（二维码、监制章、装饰线）按页面绝对坐标浮动锚定，不参与文本流。

因此本模块只在页面呈明显「票据/表单」特征时启用，其余文档仍走 pdf2docx。
实现拆成三块：form_layout_types（数据与常量）、form_layout_geometry（版面提取）、
form_layout_docx（写出 Word），这里只保留识别与编排。
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from pathlib import Path

from convert_tool.domain.exceptions import ConversionError
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

from .form_layout_docx import _set_page, _write_page
from .form_layout_geometry import _build_layout, _collect_rules, _table_region
from .form_layout_types import _INVOICE_HINTS, _MAX_FORM_PAGES


def _looks_like_form_page(page) -> bool:
    text = page.get_text("text")
    if not any(hint in text for hint in _INVOICE_HINTS):
        return False
    horizontal, vertical = _collect_rules(page)
    return _table_region(horizontal, vertical, page) is not None


def looks_like_form_document(path: Path) -> bool:
    """文档是否适合走「按坐标重建」：票据关键词 + 表格型页面。"""
    pymupdf = load_pymupdf()
    document = pymupdf.open(str(path))
    try:
        if document.page_count == 0 or document.page_count > _MAX_FORM_PAGES:
            return False
        return all(_looks_like_form_page(page) for page in document)
    finally:
        document.close()


def convert_form_document(context) -> None:
    """把票据型 PDF 按坐标重建为 DOCX。"""
    from docx import Document
    from docx.enum.section import WD_SECTION

    pymupdf = load_pymupdf()
    document = pymupdf.open(str(context.source_path))
    try:
        if getattr(document, "needs_pass", False):
            raise ConversionError("该 PDF 已加密，无法直接转换；请先解密")
        docx = Document()
        for index, page in enumerate(document):
            context.abort_if_requested()
            layout = _build_layout(page)
            if layout is None:
                raise ConversionError("页面结构无法按表单重建")
            if index:
                _set_page(docx.add_section(WD_SECTION.NEW_PAGE), page)
            _write_page(docx, page, layout)
            context.progress((index + 1) * 100 / document.page_count)
        stream = io.BytesIO()
        docx.save(stream)
        context.target_path.write_bytes(stream.getvalue())
    finally:
        document.close()


__all__: Sequence[str] = ("convert_form_document", "looks_like_form_document")
