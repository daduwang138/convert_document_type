"""页面与版面操作：合并、拆分、旋转、裁剪、页码、水印、页面管理与图片合 PDF。"""

from __future__ import annotations

import zipfile
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.converters.contracts import MAX_IMAGE_FRAMES
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

from .params import (
    MANAGE_PAGES_ACTIONS,
    CropParams,
    PageEditParams,
    PageNumberParams,
    RotateParams,
    WatermarkParams,
    _param,
    parse_page_selection,
)

_pymupdf = load_pymupdf


@contextmanager
def _opened_pdf(path: Path):
    document = _pymupdf().open(str(path))
    try:
        yield document
    finally:
        document.close()


def _save_pdf(document, target: Path) -> None:
    document.save(str(target), garbage=4, deflate=True)


def _first_pdf_source(sources: Sequence[Path]) -> Path:
    if not sources:
        raise InvalidOperationInputError("至少需要 1 个 PDF 文件")
    return sources[0]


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
                    if not isinstance(entry, (list, tuple)) or len(entry) < 3:
                        continue
                    if not isinstance(entry[2], int):
                        continue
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
    with _opened_pdf(_first_pdf_source(sources)) as document:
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
    with _opened_pdf(_first_pdf_source(sources)) as document:
        for index, page in enumerate(document):
            rect = page.rect
            y = rect.height - 24 if opts.position == "bottom" else 20
            page.insert_text((rect.width / 2 - 10, y), str(opts.start + index), fontsize=11)
        _save_pdf(document, target)


def rotate_pdf(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """旋转全部页面。angle=90|180|270。"""
    opts = RotateParams.from_mapping(params)
    with _opened_pdf(_first_pdf_source(sources)) as document:
        for page in document:
            page.set_rotation((page.rotation + opts.angle) % 360)
        _save_pdf(document, target)


def crop_pdf(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """按比例裁剪每页四周。left/right/top/bottom=裁掉百分比(0-40)。"""
    opts = CropParams.from_mapping(params)
    pymupdf = _pymupdf()
    with _opened_pdf(_first_pdf_source(sources)) as document:
        for page in document:
            rect = page.rect
            clip = pymupdf.Rect(
                rect.x0 + rect.width * opts.left / 100,
                rect.y0 + rect.height * opts.top / 100,
                rect.x1 - rect.width * opts.right / 100,
                rect.y1 - rect.height * opts.bottom / 100,
            )
            page.set_cropbox(clip)
        _save_pdf(document, target)


def edit_pages(sources: Sequence[Path], target: Path, opts: PageEditParams) -> None:
    """页面管理：删除/提取/重排/插入空白页/清理空白页/N-up/海报打印/自动纠偏/书签编辑。"""
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        total = document.page_count
        if opts.action == "insert_blank":
            selected = parse_page_selection(opts.pages, total)
            # 从后往前插，避免前面的插页把后面的位置偏移。
            for index in sorted(selected, reverse=True):
                for _ in range(opts.count):
                    page = document[index]
                    document.new_page(pno=index + 1, width=page.rect.width, height=page.rect.height)
        elif opts.action == "remove_blank":
            keep = [index for index in range(total) if not _is_blank_page(document[index])]
            if not keep:
                raise InvalidOperationInputError("所有页面都判定为空白页，已拒绝清空文档")
            document.select(keep)
        elif opts.action == "nup":
            result = _build_nup(document, opts.per_sheet)
            try:
                result.save(str(target), garbage=4, deflate=True)
            finally:
                result.close()
            return
        elif opts.action == "poster":
            result = _build_poster(document, opts.rows, opts.cols, opts.overlap_mm)
            try:
                result.save(str(target), garbage=4, deflate=True)
            finally:
                result.close()
            return
        elif opts.action == "deskew":
            result = _build_deskewed(document, opts.pages)
            try:
                result.save(str(target), garbage=4, deflate=True)
            finally:
                result.close()
            return
        elif opts.action == "toc":
            if not opts.toc:
                raise InvalidOperationInputError("toc 操作需要 toc 参数（书签 JSON 数组）")
            for _, _, page in opts.toc:
                if page > total:
                    raise InvalidOperationInputError(f"书签页码 {page} 超出范围 1-{total}")
            document.set_toc([[level, title, page] for level, title, page in opts.toc])
        else:
            selected = parse_page_selection(opts.pages, total)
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


def _is_blank_page(page) -> bool:
    """页面无可见文字、无图片、无矢量绘制时视为空白页。"""
    if page.get_text("text").strip():
        return False
    if page.get_images(full=True):
        return False
    return not page.get_drawings()


# N-up 每张纸的网格：cols × rows（输出纸张横向，阅读顺序先行后列）。
_NUP_GRIDS = {2: (2, 1), 4: (2, 2), 6: (3, 2), 9: (3, 3)}


def _build_nup(document, per_sheet: int):
    """返回把每 per_sheet 页拼成一张横向纸面的新文档（矢量与文字保持可选中）。"""
    grid = _NUP_GRIDS.get(per_sheet)
    if grid is None:
        raise InvalidOperationInputError("per_sheet 只能是 2 / 4 / 6 / 9")
    cols, rows = grid
    pymupdf = _pymupdf()
    first = document[0].rect
    # 横向纸张：长边作宽、短边作高；原页面是横向则保持不变。
    sheet_w, sheet_h = max(first.width, first.height), min(first.width, first.height)
    tile_w, tile_h = sheet_w / cols, sheet_h / rows
    output = pymupdf.open()
    try:
        for start in range(0, document.page_count, per_sheet):
            sheet = output.new_page(width=sheet_w, height=sheet_h)
            for offset in range(min(per_sheet, document.page_count - start)):
                col, row = offset % cols, offset // cols
                rect = pymupdf.Rect(
                    col * tile_w,
                    row * tile_h,
                    (col + 1) * tile_w,
                    (row + 1) * tile_h,
                )
                sheet.show_pdf_page(rect, document, start + offset)
    except Exception:
        output.close()
        raise
    return output


_DESKEW_DPI = 150


def _estimate_skew_correction(gray_image) -> float:
    """用水平投影方差估计纠偏角（度）；文本行越水平，行投影方差越大。"""
    import numpy as np
    from PIL import Image

    width, height = gray_image.size
    scale = min(1.0, 900.0 / max(width, height))
    if scale < 1.0:
        gray_image = gray_image.resize(
            (max(1, int(width * scale)), max(1, int(height * scale))),
            Image.Resampling.BILINEAR,
        )
    array = np.asarray(gray_image)
    ink_ratio = float((array < 200).mean())
    if ink_ratio < 0.002 or ink_ratio > 0.5:
        return 0.0

    def score(angle: float) -> float:
        rotated = gray_image.rotate(
            angle, resample=Image.Resampling.BILINEAR, expand=False, fillcolor=255
        )
        ink = np.asarray(rotated) < 200
        return float(ink.sum(axis=1).astype(np.float32).var())

    best_angle = 0.0
    best_score = score(0.0)
    for step in range(-10, 11):
        candidate = float(step)
        candidate_score = score(candidate)
        if candidate_score > best_score:
            best_angle, best_score = candidate, candidate_score
    coarse = best_angle
    for quarter in range(-3, 4):
        candidate = coarse + quarter * 0.25
        candidate_score = score(candidate)
        if candidate_score > best_score:
            best_angle, best_score = candidate, candidate_score
    return best_angle


def _build_deskewed(document, pages_expression: str):
    """扫描页自动纠偏：仅重排倾斜页为纠偏后的整页图像，其余页原样保留。"""
    from io import BytesIO

    from PIL import Image

    pymupdf = _pymupdf()
    total = document.page_count
    selected = (
        set(parse_page_selection(pages_expression, total))
        if pages_expression.strip()
        else set(range(total))
    )
    output = pymupdf.open()
    try:
        for index in range(total):
            page = document[index]
            if index not in selected:
                output.insert_pdf(document, from_page=index, to_page=index)
                continue
            pixmap = page.get_pixmap(dpi=_DESKEW_DPI, colorspace=pymupdf.csRGB, alpha=False)
            image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
            angle = _estimate_skew_correction(image.convert("L"))
            if abs(angle) < 0.5:
                output.insert_pdf(document, from_page=index, to_page=index)
                continue
            rotated = image.rotate(
                angle,
                resample=Image.Resampling.BICUBIC,
                expand=False,
                fillcolor=(255, 255, 255),
            )
            buffer = BytesIO()
            rotated.save(buffer, format="PNG")
            width = pixmap.width * 72.0 / _DESKEW_DPI
            height = pixmap.height * 72.0 / _DESKEW_DPI
            new_page = output.new_page(width=width, height=height)
            new_page.insert_image(pymupdf.Rect(0, 0, width, height), stream=buffer.getvalue())
    except Exception:
        output.close()
        raise
    return output


def _build_poster(document, rows: int, cols: int, overlap_mm: int):
    """海报打印：每页按 rows×cols 切成瓦片，每张瓦片单独一页，可带相邻重叠边。"""
    if rows * cols <= 1:
        raise InvalidOperationInputError("海报打印需要 rows×cols 大于 1，否则无需分块")
    overlap = overlap_mm * 72.0 / 25.4
    pymupdf = _pymupdf()
    output = pymupdf.open()
    try:
        for page in document:
            rect = page.rect
            tile_w, tile_h = rect.width / cols, rect.height / rows
            for row in range(rows):
                for col in range(cols):
                    x0 = rect.x0 + col * tile_w - (overlap if col > 0 else 0)
                    y0 = rect.y0 + row * tile_h - (overlap if row > 0 else 0)
                    x1 = rect.x0 + (col + 1) * tile_w + (overlap if col < cols - 1 else 0)
                    y1 = rect.y0 + (row + 1) * tile_h + (overlap if row < rows - 1 else 0)
                    clip = pymupdf.Rect(
                        max(rect.x0, x0),
                        max(rect.y0, y0),
                        min(rect.x1, x1),
                        min(rect.y1, y1),
                    )
                    tile = output.new_page(width=clip.width, height=clip.height)
                    tile.show_pdf_page(
                        pymupdf.Rect(0, 0, clip.width, clip.height),
                        document,
                        page.number,
                        clip=clip,
                    )
    except Exception:
        output.close()
        raise
    return output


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
    """页面管理。params: action=merge|delete|extract|reorder|insert_blank|remove_blank|nup|toc。"""
    action = _param(params, "action", "merge")
    if action not in MANAGE_PAGES_ACTIONS:
        raise InvalidOperationInputError(f"action 只能是 {' / '.join(MANAGE_PAGES_ACTIONS)}")
    if action == "merge":
        merge_pdfs(sources, target, params)
        return
    if len(sources) > 1:
        raise InvalidOperationInputError(
            f"页面{action}一次只能处理 1 个文件，当前 {len(sources)} 个"
        )
    edit_pages(sources, target, PageEditParams.from_mapping(params))
