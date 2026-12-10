"""页面与版面操作：合并、拆分、旋转、裁剪、页码、水印、页面管理与图片合 PDF。"""

from __future__ import annotations

import zipfile
from collections.abc import Mapping, Sequence
from pathlib import Path

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.converters.contracts import MAX_IMAGE_FRAMES
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

from .params import (
    CropParams,
    PageEditParams,
    PageNumberParams,
    RotateParams,
    WatermarkParams,
    _param,
    _parse_page_selection,
)

_pymupdf = load_pymupdf


def merge_pdfs(
    sources: Sequence[Path], target: Path, params: Mapping[str, str] | None = None
) -> None:
    pymupdf = _pymupdf()
    merged = pymupdf.open()
    try:
        toc: list[list] = []
        for path in sources:
            source = pymupdf.open(str(path))
            try:
                offset = merged.page_count
                merged.insert_pdf(source)
                # 书签的目标页要按已合并页数偏移；部分旧 PDF 的 toc 项可能是 4 元组（含 dest 字典），
                # 保留第 4 项以免丢失命名目标。
                for entry in source.get_toc():
                    shifted = list(entry)
                    shifted[2] += offset
                    toc.append(shifted)
            finally:
                source.close()
        if toc:
            merged.set_toc(toc)
        merged.save(str(target), garbage=4, deflate=True)
    finally:
        merged.close()


def split_pdf(
    sources: Sequence[Path], target: Path, params: Mapping[str, str] | None = None
) -> None:
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            for index in range(document.page_count):
                single = pymupdf.open()
                try:
                    single.insert_pdf(document, from_page=index, to_page=index)
                    archive.writestr(
                        f"page_{index + 1:03d}.pdf",
                        single.tobytes(garbage=4, deflate=True),
                    )
                finally:
                    single.close()
    finally:
        document.close()


def images_to_pdf(
    sources: Sequence[Path], target: Path, params: Mapping[str, str] | None = None
) -> None:
    from convert_tool.infrastructure.converters.image import embed_images_to_pdf

    embed_images_to_pdf(
        sources,
        target,
        max_frames=MAX_IMAGE_FRAMES,
        limit_message=f"合并图片总帧数超过 {MAX_IMAGE_FRAMES} 帧上限",
    )


def add_page_numbers(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """每页底部插入页码。position=bottom|top, start=起始页码。"""
    opts = PageNumberParams.from_mapping(params)
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        for index, page in enumerate(document):
            rect = page.rect
            y = rect.height - 24 if opts.position == "bottom" else 20
            page.insert_text((rect.width / 2 - 10, y), str(opts.start + index), fontsize=11)
        document.save(str(target), garbage=4, deflate=True)
    finally:
        document.close()


def rotate_pdf(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """旋转全部页面。angle=90|180|270。"""
    opts = RotateParams.from_mapping(params)
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        for page in document:
            page.set_rotation((page.rotation + opts.angle) % 360)
        document.save(str(target), garbage=4, deflate=True)
    finally:
        document.close()


def crop_pdf(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """按比例裁剪每页四周。left/right/top/bottom=裁掉百分比(0-40)。"""
    opts = CropParams.from_mapping(params)
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        for page in document:
            rect = page.rect
            clip = pymupdf.Rect(
                rect.x0 + rect.width * opts.left / 100,
                rect.y0 + rect.height * opts.top / 100,
                rect.x1 - rect.width * opts.right / 100,
                rect.y1 - rect.height * opts.bottom / 100,
            )
            page.set_cropbox(clip)
        document.save(str(target), garbage=4, deflate=True)
    finally:
        document.close()


def edit_pages(sources: Sequence[Path], target: Path, opts: PageEditParams) -> None:
    """页面管理：删除 / 提取 / 重排。action=delete|extract|reorder, pages=页码表达式。"""
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        total = document.page_count
        selected = _parse_page_selection(opts.pages, total)
        if opts.action == "delete":
            removed = set(selected)
            keep = [index for index in range(total) if index not in removed]
            if not keep:
                raise InvalidOperationInputError("不能删除全部页面")
        elif opts.action == "extract":
            keep = sorted(selected)
        else:
            if len(selected) != total or set(selected) != set(range(total)):
                raise InvalidOperationInputError(
                    f"重排需要给出 1-{total} 的全部页面各一次，收到 {len(selected)} 个"
                )
            keep = selected
        document.select(keep)
        document.save(str(target), garbage=4, deflate=True)
    finally:
        document.close()


def add_watermark(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """每页叠加文字水印。text=水印文字, opacity=透明度百分比。"""
    opts = WatermarkParams.from_mapping(params)
    text = opts.text
    opacity = opts.opacity
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        for page in document:
            rect = page.rect
            fontsize = max(12.0, min(rect.width, rect.height) / 8)
            pivot = pymupdf.Point(rect.width / 2, rect.height / 2)
            morph = (pivot, pymupdf.Matrix(1, 1).prerotate(-45))
            # 内置字体不含 CJK，中文水印改用 pymupdf 自带的简体中文基字体。
            fontname = "china-s" if any(ord(char) > 127 for char in text) else "helv"
            page.insert_text(
                (rect.width * 0.1, rect.height / 2),
                text,
                fontsize=fontsize,
                fontname=fontname,
                morph=morph,
                fill_opacity=opacity / 100,
                color=(0.6, 0.6, 0.6),
                overlay=True,
            )
        document.save(str(target), garbage=4, deflate=True)
    finally:
        document.close()


def manage_pages(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """页面管理。params: action=merge|delete|extract|reorder, pages=页码表达式。"""
    action = _param(params, "action", "merge")
    if action == "merge":
        merge_pdfs(sources, target, params)
        return
    if action not in ("delete", "extract", "reorder"):
        raise InvalidOperationInputError("action 只能是 merge / delete / extract / reorder")
    if len(sources) > 1:
        raise InvalidOperationInputError(
            f"页面{action}一次只能处理 1 个文件，当前 {len(sources)} 个"
        )
    edit_pages(sources, target, PageEditParams.from_mapping(params))
