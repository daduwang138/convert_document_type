"""超大 PDF 分块转换：切片 → 逐块 pdf2docx → 合并成一个 DOCX。

为什么需要：pdf2docx 的版面分析阶段（`page.get_texttrace`）随页数超线性变慢，
911 页、111 MB 的样本跑 4 分钟仍未进入逐页转换。按 100 页切片后单块 39 秒，
整份可按块推进、可显示进度、可对单块设超时，行为从「不可预测」变成「线性可估」。

合并要点：python-docx 没有现成的多文档合并，直接拼 body 会让图片关系（r:embed）
指向错误的 part。这里复制 XML 时重建关系表——图片用
`base.part.get_or_add_image_part()` 重新入包（同名自动去重），外链按原类型重新关联，
再把 `r:embed` / `r:link` / `r:id` 改写成新 rId。
"""

from __future__ import annotations

import copy
import io
from pathlib import Path

from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml.ns import qn

_R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
# 需要改写的 rId 属性：图片嵌入/外链、超链接、图表引用
_RID_ATTRS = ("embed", "link", "id", "pict", "dm", "lo", "qs", "cs")

# 超过该页数走分块路径；单块页数
CHUNK_THRESHOLD_PAGES = 200
CHUNK_SIZE_PAGES = 100


def page_count(pdf_path: Path) -> int:
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    pymupdf = load_pymupdf()
    document = pymupdf.open(str(pdf_path))
    try:
        return document.page_count
    finally:
        document.close()


def split_pdf(pdf_path: Path, folder: Path, size: int = CHUNK_SIZE_PAGES) -> list[Path]:
    """按页数切片，返回切片路径列表；`insert_pdf` 只复制被选页面的资源。"""
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    pymupdf = load_pymupdf()
    source = pymupdf.open(str(pdf_path))
    parts: list[Path] = []
    try:
        total = source.page_count
        for start in range(0, total, size):
            end = min(start + size, total)
            part = pymupdf.open()
            try:
                part.insert_pdf(source, from_page=start, to_page=end - 1)
                target = folder / f"chunk_{start:04d}_{end:04d}.pdf"
                part.save(str(target), garbage=3, deflate=True)
                parts.append(target)
            finally:
                part.close()
    finally:
        source.close()
    return parts


def _rewrite_rids(element, mapping: dict[str, str]) -> None:
    """把元素树里的 rId 按 mapping 改写。"""
    for node in element.iter():
        for attr in list(node.attrib):
            if not attr.startswith(f"{{{_R_NS}}}"):
                continue
            key = attr.split("}", 1)[1]
            if key in _RID_ATTRS:
                value = node.attrib[attr]
                if value in mapping:
                    node.attrib[attr] = mapping[value]


def merge_docx(parts: list[Path], target: Path) -> None:
    """把多个 DOCX 依次合并到第一个，最后另存为 target。"""
    if not parts:
        raise ValueError("没有可合并的 DOCX 分块")

    base = Document(str(parts[0]))
    body = base.element.body
    section = body.find(qn("w:sectPr"))

    def append(element) -> None:
        # sectPr 必须是 body 的最后一个元素，新内容插在它前面
        if section is not None:
            section.addprevious(element)
        else:
            body.append(element)

    for part in parts[1:]:
        chunk = Document(str(part))
        mapping: dict[str, str] = {}
        for rid, rel in chunk.part.rels.items():
            if rel.reltype == RT.IMAGE:
                new_rid, _ = base.part.get_or_add_image(io.BytesIO(rel.target_part.blob))
                mapping[rid] = new_rid
            elif rel.is_external:
                mapping[rid] = base.part.relate_to(rel.target_ref, rel.reltype, is_external=True)
        # 分块之间加分页，避免两段内容粘在同一页
        append(_page_break())
        for element in chunk.element.body.iterchildren():
            if element.tag == qn("w:sectPr"):
                continue
            cloned = copy.deepcopy(element)
            _rewrite_rids(cloned, mapping)
            append(cloned)
    base.save(str(target))


def _page_break():
    from docx.oxml import OxmlElement

    paragraph = OxmlElement("w:p")
    run = OxmlElement("w:r")
    br = OxmlElement("w:br")
    br.set(qn("w:type"), "page")
    run.append(br)
    paragraph.append(run)
    return paragraph
