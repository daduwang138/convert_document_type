"""大 DOCX 按分节边界切分，供 Office 分页统计分段执行。

固定版式/整页原图产物每页一个 ``w:sectPr``（nextPage），各节分页互不影响，
把整份几百页文档切成若干 100–150 节的小文档后逐段交给 Word/WPS 统计页数再求和，
可以避免一次性打开超大 DOCX 的峰值内存；含 continuous/nextColumn 等连续分节的
流式文档不做切分，直接走整份统计，保证分页结果与原文一致。
"""

from __future__ import annotations

import copy
import posixpath
import zipfile
from pathlib import Path

from docx.oxml.ns import qn
from lxml import etree

_DOC_PART = "word/document.xml"
_DOC_RELS = "word/_rels/document.xml.rels"
_R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_RID_ATTRS = ("embed", "link", "id", "pict", "dm", "lo", "qs", "cs")
# 只拆纯固定版式/整页原图常见的关系类型；图表/OLE 等复合部件原样走整份统计。
_ALLOWED_REL_TYPES = {
    "image",
    "styles",
    "stylesWithEffects",
    "settings",
    "webSettings",
    "fontTable",
    "theme",
    "customXml",
    "numbering",
    "hyperlink",
}
SEGMENT_MIN_SECTIONS = 200
SEGMENT_SECTIONS_PER_PART = 150


def _section_type(sect_pr) -> str:
    node = sect_pr.find(qn("w:type"))
    if node is None:
        return "nextPage"
    return str(node.get(qn("w:val")) or "nextPage")


def _boundary_paragraph_ok(paragraph) -> bool:
    """分节符段落只能含 ``w:pPr/w:sectPr``，避免切分时丢掉同段其他内容。"""
    for child in paragraph:
        if child.tag != qn("w:pPr"):
            return False
        for item in child:
            if item.tag != qn("w:sectPr"):
                return False
    return True


def _collect_groups(
    body, document_root, min_sections: int = SEGMENT_MIN_SECTIONS
) -> list[list] | None:
    """按节把 body 顶层元素分组；每页一个分节符；不合条件返回 None。"""
    sections = list(document_root.iter(qn("w:sectPr")))
    if len(sections) < min_sections:
        return None
    if any(_section_type(node) != "nextPage" for node in sections):
        return None
    groups: list[list] = []
    current: list = []
    final_sect = None
    for child in body:
        if child.tag == qn("w:sectPr"):
            final_sect = child
            continue
        current.append(child)
        if child.tag != qn("w:p"):
            continue
        ppr = child.find(qn("w:pPr"))
        if ppr is None:
            continue
        sect = ppr.find(qn("w:sectPr"))
        if sect is None:
            continue
        if not _boundary_paragraph_ok(child):
            return None
        groups.append(current)
        current = []
    if final_sect is not None:
        if current and any(child.tag != qn("w:p") for child in current):
            return None
        current.append(final_sect)
    if current:
        groups.append(current)
    # 每节末尾都应有 sectPr（段落级或 body 级），且数量与分节数一致。
    if len(groups) != len(sections) or len(groups) < 2:
        return None
    return groups


def _used_rids(elements: list) -> set[str]:
    used: set[str] = set()
    for element in elements:
        nodes = [element, *element.iter()]
        for node in nodes:
            for key, value in node.attrib.items():
                if not key.startswith(f"{{{_R_NS}}}"):
                    continue
                if key.split("}", 1)[1] in _RID_ATTRS:
                    used.add(value)
    return used


def split_docx_sections(
    docx_path: Path,
    folder: Path,
    *,
    sections_per_part: int = SEGMENT_SECTIONS_PER_PART,
    min_sections: int = SEGMENT_MIN_SECTIONS,
) -> list[Path] | None:
    """按 nextPage 分节边界切分大 DOCX；不满足条件或损坏时返回 None。

    返回按原顺序排列的分块路径。切分不改变每节内容、页面尺寸与图片关系；
    分块之间仅去掉尾随分节符段落，并把该节 sectPr 移到 body 级，避免 Word
    在分块末尾多渲染一页空白。
    """
    try:
        with zipfile.ZipFile(docx_path) as archive:
            names = [info.filename for info in archive.infolist()]
            if _DOC_PART not in names or _DOC_RELS not in names:
                return None
            xml_blob = archive.read(_DOC_PART)
            rels_blob = archive.read(_DOC_RELS)
        root = etree.fromstring(xml_blob)
        body = root.find(qn("w:body"))
        if body is None:
            return None
        groups = _collect_groups(body, root, min_sections)
        if groups is None:
            return None
        if sections_per_part < 1:
            sections_per_part = 1

        rels_root = etree.fromstring(rels_blob)
        relmap = {rel.get("Id"): rel for rel in rels_root}
        for rel in rels_root:
            rel_type = str(rel.get("Type") or "").rsplit("/", 1)[-1]
            if rel_type not in _ALLOWED_REL_TYPES:
                return None

        folder.mkdir(parents=True, exist_ok=True)
        parts: list[Path] = []
        nsmap = dict(root.nsmap)
        total = len(groups)
        for start in range(0, total, sections_per_part):
            subset = [list(group) for group in groups[start : start + sections_per_part]]
            if start + sections_per_part < total:
                # 非末块：将最后一节的段落级 sectPr 挪到 body 级。
                last_group = subset[-1]
                if not last_group or last_group[-1].tag != qn("w:p"):
                    return None
                last_paragraph = last_group[-1]
                sect_pr = last_paragraph.find(qn("w:pPr"))
                if sect_pr is None:
                    return None
                sect_node = sect_pr.find(qn("w:sectPr"))
                if sect_node is None:
                    return None
                last_group[-1] = copy.deepcopy(sect_node)

            out_root = etree.Element(root.tag, nsmap=nsmap)
            out_body = etree.SubElement(out_root, qn("w:body"))
            elements_to_copy = [
                child for group in subset for child in group if child.tag != qn("w:sectPr")
            ]
            used_rids = _used_rids(elements_to_copy)
            for group in subset:
                for child in group:
                    out_body.append(copy.deepcopy(child))

            out_rels = etree.Element(rels_root.tag, nsmap=rels_root.nsmap)
            keep_targets: set[str] = set()
            for rid, rel in relmap.items():
                if rel.get("Type", "").endswith("/image") and rid not in used_rids:
                    continue
                out_rels.append(copy.deepcopy(rel))
                if rel.get("TargetMode") != "External":
                    target = str(rel.get("Target") or "")
                    keep_targets.add(posixpath.normpath(posixpath.join("word", target)))

            part = folder / f"part_{start // sections_per_part:03d}.docx"
            with (
                zipfile.ZipFile(docx_path) as source,
                zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as output,
            ):
                for name in names:
                    if name in {_DOC_PART, _DOC_RELS}:
                        continue
                    if name.startswith("word/media/") and name not in keep_targets:
                        continue
                    output.writestr(name, source.read(name))
                output.writestr(
                    _DOC_PART,
                    etree.tostring(
                        out_root, xml_declaration=True, encoding="UTF-8", standalone=True
                    ),
                )
                output.writestr(
                    _DOC_RELS,
                    etree.tostring(
                        out_rels, xml_declaration=True, encoding="UTF-8", standalone=True
                    ),
                )
            parts.append(part)
        return parts if len(parts) >= 2 else None
    except (OSError, KeyError, ValueError, zipfile.BadZipFile, etree.XMLSyntaxError):
        return None
