"""空格恢复 pass：修复 pdf2docx 丢失英文单词间空格的问题。

PyMuPDF 1.28 把空格作为独立 span 输出，而 pdf2docx 的 spans 重建会丢弃无样式
的空白 span，导致英文正文变成 ``Spectralreductionofsample`` 这种单词粘连。
这里从源 PDF 的原始文本流保留空白，按段落（去空白后）在流中唯一匹配，再把
缺失的空格插回原有 ``w:t`` 节点，保留原有 run 格式，不做整段重排。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

from ..source_cache import active_cache_for

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查
    from docx.document import Document as DocumentObject

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_LONG_ASCII = re.compile(r"[A-Za-z]{12,}")


def _streams(source_pdf: Path) -> tuple[str, str, list[int]]:
    """返回 (去空白紧凑流, 原始流, 紧凑流每个字符在原始流中的偏移)。"""
    cache = active_cache_for(source_pdf)
    if cache is not None:
        original = cache.full_text()
    else:
        pymupdf = load_pymupdf()
        document = pymupdf.open(str(source_pdf))
        try:
            original = "".join(page.get_text("text") for page in document)
        finally:
            document.close()
    offsets = [index for index, char in enumerate(original) if not char.isspace()]
    compact = "".join(original[index] for index in offsets)
    return compact, original, offsets


def _spaced_slice(original: str, offsets: list[int], start: int, length: int) -> str:
    begin = offsets[start]
    end = offsets[start + length - 1]
    raw = original[begin : end + 1]
    return re.sub(r"\s+", " ", raw).strip()


def _restore_paragraph(text_nodes, compact: str, original: str, offsets: list[int]) -> bool:
    text = "".join(node.text or "" for node in text_nodes)
    if not _LONG_ASCII.search(text):
        return False
    compact_text = "".join(char for char in text if not char.isspace())
    if len(compact_text) < 12:
        return False
    hit = compact.find(compact_text)
    if hit == -1 or compact.find(compact_text, hit + 1) != -1:
        return False
    spaced = _spaced_slice(original, offsets, hit, len(compact_text))
    if spaced.replace(" ", "") != compact_text or spaced == text:
        return False

    needed: list[bool] = [False] * len(compact_text)
    cursor = 0
    for char in spaced:
        if char.isspace():
            if cursor < len(needed):
                needed[cursor] = True
        else:
            cursor += 1

    cursor = 0
    last_char = ""
    for node in text_nodes:
        current = node.text or ""
        if not current:
            continue
        pieces: list[str] = []
        for char in current:
            if char.isspace():
                pieces.append(char)
                last_char = char
                continue
            if needed[cursor] and not last_char.isspace():
                pieces.append(" ")
            pieces.append(char)
            last_char = char
            cursor += 1
        node.text = "".join(pieces)
        node.set(_XML_SPACE, "preserve")
    return True


def restore_spaces(docx_path: Path | DocumentObject, source_pdf: Path) -> int:
    """按源 PDF 文本流恢复段落内丢失的空格，返回改写的段落数。"""
    from docx.oxml.ns import qn

    from ..docx_session import commit_docx, load_docx

    compact, original, offsets = _streams(Path(source_pdf))
    if not compact:
        return 0
    document, owned = load_docx(docx_path)
    changed = 0
    for paragraph in document.element.body.iter(qn("w:p")):
        nodes = [
            node
            for node in paragraph.iter(qn("w:t"))
            if not any(
                ancestor.tag in (qn("w:fldSimple"), qn("w:instrText"))
                for ancestor in node.iterancestors()
            )
        ]
        if not nodes:
            continue
        if _restore_paragraph(nodes, compact, original, offsets):
            changed += 1
    if changed:
        commit_docx(document, docx_path, owned=owned)
    return changed
