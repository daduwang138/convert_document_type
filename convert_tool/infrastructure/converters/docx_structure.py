"""DOCX 产物结构检查：供转换器上报产物形态与结构评测工具共用同一统计口径。

直接流式解析 ``word/document.xml``，不依赖 python-docx，也不启动 Office。
表格单元格里的段落计入正文（随表格重排）；只统计有文字的段落，保留原版式
每页留下的占位空段不计入。
"""

from __future__ import annotations

import zipfile
from collections import Counter
from pathlib import Path
from typing import Any
from xml.etree.ElementTree import iterparse

from convert_tool.domain.value_objects import ArtifactInfo

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"

KIND_LABELS = {
    "reflow": "可编辑",
    "mixed": "部分定位",
    "fixed": "保留原版式",
    "raster": "整页图片",
}


FIXED_TEXTBOX_RATIO = 0.95


def classify(counts: dict, images: int = 0) -> str:
    """按文字所在的位置判断产物形态。"""
    if counts["chars"] == 0:
        return "raster" if images else "empty"
    if counts["textboxes"] == 0:
        return "reflow"
    body = counts.get("body_paragraphs", 0)
    if body == 0:
        return "fixed"
    textbox_paragraphs = counts.get("textbox_paragraphs")
    if textbox_paragraphs is not None:
        total = body + textbox_paragraphs
        if total and textbox_paragraphs / total >= FIXED_TEXTBOX_RATIO:
            return "fixed"
    return "mixed"


def inspect_docx(path: Path) -> dict[str, Any]:
    """流式解析 document.xml 统计产物结构；大文档也不会把整份 XML 读进内存。"""
    counts = {
        "body_paragraphs": 0,
        "textbox_paragraphs": 0,
        "textboxes": 0,
        "tables": 0,
        "table_rows": 0,
        "list_items": 0,
        "omml": 0,
        "chars": 0,
    }
    styles: Counter[str] = Counter()
    # 每个尚未闭合的段落记录两项：是否有文字、是否为列表项。
    paragraph_flags: list[list[bool]] = []
    textbox_depth = 0
    depth = 0

    with zipfile.ZipFile(path) as archive:
        images = sum(1 for name in archive.namelist() if name.startswith("word/media/"))
        with archive.open("word/document.xml") as stream:
            for event, elem in iterparse(stream, events=("start", "end")):
                tag = elem.tag
                if event == "start":
                    depth += 1
                    if tag == _W + "txbxContent":
                        counts["textboxes"] += 1
                        textbox_depth += 1
                    elif tag == _W + "p":
                        paragraph_flags.append([False, False])
                    elif tag == _W + "tbl":
                        counts["tables"] += 1
                    elif tag == _W + "tr":
                        counts["table_rows"] += 1
                    elif tag == _W + "pStyle":
                        name = elem.get(_W + "val", "")
                        styles[name] += 1
                        # 列表可以只靠段落样式实现，段落里不一定带编号属性。
                        if name.startswith("List") and paragraph_flags:
                            paragraph_flags[-1][1] = True
                    elif tag == _W + "numPr":
                        if paragraph_flags:
                            paragraph_flags[-1][1] = True
                    elif tag == _M + "oMath":
                        counts["omml"] += 1
                    continue

                if tag in (_W + "t", _M + "t"):
                    value = elem.text or ""
                    if value.strip():
                        counts["chars"] += len(value)
                        if paragraph_flags:
                            paragraph_flags[-1][0] = True
                elif tag == _W + "txbxContent":
                    textbox_depth -= 1
                elif tag == _W + "p" and paragraph_flags:
                    has_text, is_list = paragraph_flags.pop()
                    if has_text:
                        key = "textbox_paragraphs" if textbox_depth else "body_paragraphs"
                        counts[key] += 1
                    if is_list:
                        counts["list_items"] += 1
                depth -= 1
                # 只保留 body 的直接子节点之前的部分：段落和表格处理完立即释放，
                # 否则近千页文档的 XML 会整体留在内存里。
                if depth == 2:
                    elem.clear()

    text_paragraphs = counts["body_paragraphs"] + counts["textbox_paragraphs"]
    heading_paragraphs = sum(
        number
        for name, number in styles.items()
        if name.lower().startswith("heading") or name.startswith("标题")
    )
    result: dict[str, Any] = dict(counts)
    result.update(
        {
            "images": images,
            "styles": dict(sorted(styles.items())),
            "heading_paragraphs": heading_paragraphs,
            "editable_ratio": (
                counts["body_paragraphs"] / text_paragraphs if text_paragraphs else None
            ),
            "kind": classify(counts, images),
        }
    )
    return result


def artifact_info_from_docx(
    path: Path,
    *,
    source_pages: int | None = None,
    output_pages: int | None = None,
) -> ArtifactInfo | None:
    """把最终 DOCX 的结构统计转成上报给任务记录的 ``ArtifactInfo``。"""
    stats = inspect_docx(path)
    kind = stats["kind"]
    if kind not in KIND_LABELS:
        return None
    text_paragraphs = stats["body_paragraphs"] + stats["textbox_paragraphs"]
    textbox_ratio = stats["textbox_paragraphs"] / text_paragraphs if text_paragraphs else None
    page_count_match = (
        output_pages == source_pages
        if output_pages is not None and source_pages is not None
        else None
    )
    return ArtifactInfo(
        kind=kind,
        textbox_ratio=textbox_ratio,
        table_count=stats["tables"],
        page_count_match=page_count_match,
        source_pages=source_pages,
        output_pages=output_pages,
    )
