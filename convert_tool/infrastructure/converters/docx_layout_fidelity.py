"""pdf → docx 之后的阅读顺序与图片位置修复。

pdf2docx 对两类版面会「排版跑」：
* 双栏：把同一 y 行的左右栏文字合并成一个段落，阅读顺序变成「左1右1左2右2」；
* 浮动图：把图片统一推到正文末尾，丢失图文环绕的相对位置。

这里只在**安全条件**下修复（纯文本双栏 / 单图 + 文本），有表格、多图等复杂
结构时跳过，避免误伤。修复依据来自源 PDF 的坐标与 `reading_order.order_blocks`。

各修复 pass 已按职责拆到同包 ``fidelity/docx_*.py``；本模块保留阅读顺序修复，
并作为旧导入路径的门面只 re-export 公共 ``restore_*`` 入口。
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from .docx_session import commit_docx as commit_docx
from .docx_session import load_docx as load_docx
from .fidelity.docx_figures import restore_image_position as restore_image_position
from .fidelity.docx_formula_fixed import (
    restore_formulas_fixed_layout as restore_formulas_fixed_layout,
)
from .fidelity.docx_formula_ocr import restore_formulas_ocr as restore_formulas_ocr
from .fidelity.docx_formula_text import restore_formulas as restore_formulas
from .fidelity.docx_tables import restore_degenerate_tables as restore_degenerate_tables
from .fidelity.docx_tables import restore_merged_columns as restore_merged_columns
from .fidelity.docx_tables import restore_repeated_table_headers as restore_repeated_table_headers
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
