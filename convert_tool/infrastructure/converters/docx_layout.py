"""pdf → docx 之后的通用版式修复。

pdf2docx 按页面几何还原版面，会有几类共性问题，与具体文件无关：
* 目录条目被并成一个两端对齐段落（见 ``docx_toc``）；
* 双栏/窄栏页面的右缩进被原样保留，转成单栏后每行只写半页；
* 正文段落内残留硬换行（``w:br`` / ``w:cr``），文字无法自然回流；
* 长正文段落被误判为居中。

这里按「字号 + 字数 + 缩进占版心比例」这些版面特征判定，不依赖具体内容。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from .docx_session import commit_docx, load_docx

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查
    from docx.document import Document as DocumentObject

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_BODY_MAX_PT = 14.0
_NARROW_RATIO = 0.4
_SHORT_TEXT = 20
_LONG_TEXT = 40
_SENTENCE_END = "。！？；!?;…"
_ITEM_START = re.compile(
    r"^\s*(\d+[.、)）]|[（(]\d+[)）]|[•·▪◦*]\s*|[（(]?[一二三四五六七八九十百零〇]+[)）、]|"
    r"第[一二三四五六七八九十百零〇\d]+[项条章节点])"
)


def _length_pt(length) -> float:
    return length.pt if length is not None else 0.0


def usable_width_pt(document) -> float:
    """版心宽度（页面宽减左右页边距），单位磅。"""
    from docx.shared import Emu

    if not document.sections:
        return 0.0
    section = document.sections[0]
    page = section.page_width
    if page is None:
        return 0.0
    left = section.left_margin or 0
    right = section.right_margin or 0
    return Emu(page - left - right).pt


def _body_size(paragraph) -> float | None:
    for run in paragraph.runs:
        if run.text.strip() and run.font.size is not None:
            return run.font.size.pt
    style_size = paragraph.style.font.size if paragraph.style is not None else None
    return style_size.pt if style_size is not None else None


def _drop_breaks(paragraph) -> int:
    """删掉段落内的硬换行；两侧都是西文单词时补一个空格。

    句末标点之后、编号或项目符号之前的换行承载分段语义，予以保留。
    pdf2docx 常把换行放在独立 run 里，因此按 w:t / w:br 的文档顺序配对判断。
    """
    tokens = [
        ("br" if element.tag in (f"{_W}br", f"{_W}cr") else "t", element)
        for element in paragraph._p.iter()
        if element.tag in (f"{_W}t", f"{_W}br", f"{_W}cr")
    ]
    removed = 0
    for index, (kind, node) in enumerate(tokens):
        if kind != "br" or index == 0 or index + 1 >= len(tokens):
            continue
        before_kind, before = tokens[index - 1]
        after_kind, after = tokens[index + 1]
        if before_kind != "t" or after_kind != "t" or not before.text or not after.text:
            continue
        if before.text.rstrip()[-1:] in _SENTENCE_END or _ITEM_START.match(after.text):
            continue
        if (
            before.text[-1].isascii()
            and before.text[-1].isalnum()
            and after.text[0].isascii()
            and after.text[0].isalnum()
        ):
            after.text = " " + after.text
        run = node.getparent()
        run.remove(node)
        if len(run) == 0:
            run.getparent().remove(run)
        removed += 1
    return removed


def normalize_layout(docx_path: Path | DocumentObject) -> int:
    """按版面特征修掉缩进、硬换行与错误居中，返回被调整的段落数。

    python-docx 缺失时静默返回 0，不影响正常转换结果。
    `docx_path` 可以是路径（独立调用，自己落盘），也可以是 FidelityChain 传来的
    已打开 Document（共享会话，由链统一落盘）。
    """
    try:
        from docx.enum.text import WD_ALIGN_PARAGRAPH
        from docx.shared import Pt
    except ImportError:  # pragma: no cover - 可选依赖
        return 0

    document, owned = load_docx(docx_path)
    usable = usable_width_pt(document)

    adjusted = 0
    for paragraph in document.paragraphs:
        text = paragraph.text.strip()
        if not text:
            continue
        size = _body_size(paragraph)
        if size is not None and size > _BODY_MAX_PT:
            continue  # 标题，保持版面原样
        fmt = paragraph.paragraph_format
        narrow = usable > 0 and _length_pt(fmt.right_indent) >= usable * _NARROW_RATIO
        changed = False
        if narrow and len(text) >= _SHORT_TEXT:
            fmt.right_indent = Pt(0)
            changed = True
        if (narrow or len(text) >= _LONG_TEXT) and _drop_breaks(paragraph):
            changed = True
        if len(text) >= _LONG_TEXT and paragraph.alignment == WD_ALIGN_PARAGRAPH.CENTER:
            paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
            changed = True
        if changed:
            adjusted += 1

    if adjusted:
        commit_docx(document, docx_path, owned=owned)
    return adjusted
