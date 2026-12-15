"""混合来源合并（Word / PPT / Excel / 图片 / PDF → 一份 PDF）与多图合成一张。

设计要点：
- **统一底座**：任何来源先规范化成一页页 PDF（Word/PPT/Excel 走套件导出，图片按物理尺寸嵌页），
  再复用 `merge_pdfs` 合并 —— 这样书签偏移、页序、页面尺寸只有一套逻辑。
- **页序即用户拖入顺序**，每个来源生成一个一级书签，合并后能直接跳回原文件。
- **精度优先**：Office 来源一律走 WPS / Microsoft Office COM 或 LibreOffice 的真实排版，
  不允许用"内置排版"凑合，否则合并结果的分页会和原文对不上（明确报错优于静默降级）。
- 多图合成一张只做拼接/网格，不做滤镜与缩放裁剪：保持等比、留白居中，底色可配。
"""

from __future__ import annotations

import math
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path

from convert_tool.domain.exceptions import ConversionError, InvalidOperationInputError
from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

_pymupdf = load_pymupdf

_OFFICE_SUITE = ("doc", "docx", "ppt", "pptx", "xls", "xlsx", "odt", "ods", "rtf")
_IMAGES = ("jpg", "png", "bmp", "tiff", "webp", "gif", "heic")


def _engine_factory():
    """排版引擎装配点；单独提出来是为了让「缺套件」这条分支可被单测替换。"""
    from convert_tool.infrastructure.external.libreoffice import LibreOfficeRunner
    from convert_tool.infrastructure.external.office_com import OfficeComRunner
    from convert_tool.infrastructure.external.office_engine import OfficeEngine

    return OfficeEngine(LibreOfficeRunner(None), OfficeComRunner())


def _office_to_pdf(source: Path, target: Path) -> None:
    """Word / PPT / Excel → PDF，只用真实套件（WPS / Office / LibreOffice）。"""
    from convert_tool.infrastructure.converters.office import LibreOfficeConverter

    engine = _engine_factory()
    if not engine.supports(FileFormat(source.suffix.lstrip(".").lower())):
        raise ConversionError(
            f"{source.name} 需要本机安装 Microsoft Office / WPS 或 LibreOffice 才能合并："
            "混合合并按「先还原版式、再合并页序」处理，缺少排版引擎会把页数弄错。"
        )
    converter = LibreOfficeConverter(engine)
    key = ConversionKey(FileFormat(source.suffix.lstrip(".")), FileFormat("pdf"))
    converter.convert(ConversionContext(key, source, target))


def _image_to_pdf(source: Path, target: Path) -> None:
    from convert_tool.infrastructure.converters.image import embed_images_to_pdf

    embed_images_to_pdf([source], target, max_frames=1, limit_message="单张图片无需分帧")


def _normalized_pdfs(sources: Sequence[Path], workdir: Path) -> list[tuple[Path, str]]:
    """把每个来源变成 PDF，返回 (pdf 路径, 书签标题)；临时文件由调用方清理。"""
    prepared: list[tuple[Path, str]] = []
    for index, source in enumerate(sources):
        suffix = source.suffix.lstrip(".").lower()
        if suffix == "pdf":
            prepared.append((source, source.stem))
            continue
        target = workdir / f"{index:03d}_{source.stem}.pdf"
        if suffix in _OFFICE_SUITE:
            _office_to_pdf(source, target)
        elif suffix in _IMAGES:
            _image_to_pdf(source, target)
        else:
            raise InvalidOperationInputError(
                f"混合合并不支持 {source.name}（{suffix or '无扩展名'}）："
                "支持 PDF、Word、PPT、Excel 与常见图片格式"
            )
        prepared.append((target, source.stem))
    return prepared


def merge_documents(
    sources: Sequence[Path], target: Path, params: Mapping[str, str] | None = None
) -> None:
    """按传入顺序合并任意来源，输出一份 PDF（每个来源一个一级书签）。"""
    if not sources:
        raise InvalidOperationInputError("混合合并至少需要 1 个文件")
    pymupdf = _pymupdf()
    options = dict(params or {})
    keep_bookmarks = str(options.get("bookmark", "on")).strip().lower() not in (
        "off",
        "0",
        "false",
        "no",
    )
    with tempfile.TemporaryDirectory(prefix="convert-merge-") as raw:
        prepared = _normalized_pdfs(sources, Path(raw))
        merged = pymupdf.open()
        try:
            toc: list[list] = []
            for order, (path, title) in enumerate(prepared, start=1):
                document = pymupdf.open(str(path))
                try:
                    if document.page_count == 0:
                        raise ConversionError(f"{title} 没有可合并的页面")
                    offset = merged.page_count
                    merged.insert_pdf(document)
                    toc.append([1, title or f"文件 {order}", offset + 1])
                finally:
                    document.close()
            if toc and keep_bookmarks:
                merged.set_toc(toc)
            merged.save(str(target), garbage=4, deflate=True)
        finally:
            merged.close()


def image_collage(
    sources: Sequence[Path], target: Path, params: Mapping[str, str] | None = None
) -> None:
    """多张图片合成一张。

    params（都可省略）：
    - `columns`：列数；默认按张数开方取整，让结果接近正方形
    - `direction`：`grid`（默认）/ `vertical`（纵向长图）/ `horizontal`（横向长图）
    - `gap`：间距像素（默认 12）
    - `background`：底色，`#ffffff` 或 `white`/`black`（默认白）
    - `max_width`：成图最大宽度，超过则整体等比缩小（默认 4000）
    """
    from PIL import Image

    from convert_tool.infrastructure.image_support import open_image, register_heif_support

    if len(sources) < 2:
        raise InvalidOperationInputError("多图合成至少需要 2 张图片")
    register_heif_support()

    options = dict(params or {})
    gap = max(0, int(options.get("gap", 12) or 0))
    direction = str(options.get("direction", "grid")).strip().lower()
    background = _background_color(str(options.get("background", "#ffffff")))
    max_width = max(200, int(options.get("max_width", 4000) or 4000))

    images = []
    try:
        for path in sources:
            with open_image(path) as raw:
                frame = raw.convert("RGBA")
                if frame.getexif() is not None:
                    from PIL import ImageOps

                    frame = ImageOps.exif_transpose(frame)
                images.append(frame.copy())
        columns = _columns(len(images), options.get("columns"), direction)
        rows = math.ceil(len(images) / columns)

        cell_width = max(image.width for image in images)
        cell_height = max(image.height for image in images)
        canvas_width = columns * cell_width + gap * (columns + 1)
        canvas_height = rows * cell_height + gap * (rows + 1)
        canvas = Image.new("RGBA", (canvas_width, canvas_height), background)

        for index, image in enumerate(images):
            row, column = divmod(index, columns)
            left = gap + column * (cell_width + gap) + (cell_width - image.width) // 2
            top = gap + row * (cell_height + gap) + (cell_height - image.height) // 2
            canvas.alpha_composite(image, (left, top))

        if canvas.width > max_width:
            scale = max_width / canvas.width
            canvas = canvas.resize(
                (max_width, max(1, round(canvas.height * scale))), Image.Resampling.LANCZOS
            )
        _save_image(canvas, target)
    finally:
        for image in images:
            image.close()


def _columns(count: int, requested: object, direction: str) -> int:
    if direction == "vertical":
        return 1
    if direction == "horizontal":
        return count
    if requested:
        try:
            return max(1, min(count, int(str(requested))))
        except ValueError:
            pass
    return max(1, math.ceil(math.sqrt(count)))


def _background_color(value: str) -> tuple[int, int, int, int]:
    named = {"white": (255, 255, 255, 255), "black": (0, 0, 0, 255)}
    text = value.strip().lower()
    if text in named:
        return named[text]
    if text.startswith("#") and len(text) in (4, 7):
        digits = text[1:]
        if len(digits) == 3:
            digits = "".join(char * 2 for char in digits)
        try:
            return (int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16), 255)
        except ValueError:
            pass
    return (255, 255, 255, 255)


def _save_image(canvas, target: Path) -> None:
    suffix = target.suffix.lower()
    if suffix in (".jpg", ".jpeg"):
        canvas.convert("RGB").save(target, "JPEG", quality=92, subsampling=0, optimize=True)
    elif suffix == ".webp":
        canvas.save(target, "WEBP", quality=92)
    else:
        canvas.save(target, "PNG", optimize=True)
