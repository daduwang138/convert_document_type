from __future__ import annotations

import zipfile
from collections.abc import Mapping, Sequence
from pathlib import Path

from convert_tool.domain.exceptions import ConversionError, InvalidOperationInputError
from convert_tool.infrastructure.converters.contracts import MAX_IMAGE_FRAMES
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

_pymupdf = load_pymupdf


def merge_pdfs(sources: Sequence[Path], target: Path, params: Mapping[str, str] | None = None) -> None:
    pymupdf = _pymupdf()
    merged = pymupdf.open()
    try:
        for path in sources:
            source = pymupdf.open(str(path))
            try:
                merged.insert_pdf(source)
            finally:
                source.close()
        merged.save(str(target), garbage=4, deflate=True)
    finally:
        merged.close()


def split_pdf(sources: Sequence[Path], target: Path, params: Mapping[str, str] | None = None) -> None:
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


def compress_pdf(sources: Sequence[Path], target: Path, params: Mapping[str, str] | None = None) -> None:
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        document.save(str(target), garbage=4, deflate=True, clean=True)
    finally:
        document.close()


def images_to_pdf(sources: Sequence[Path], target: Path, params: Mapping[str, str] | None = None) -> None:
    from PIL import Image, ImageSequence

    frames: list[Image.Image] = []
    for path in sources:
        with Image.open(path) as image:
            frame_count = getattr(image, "n_frames", 1)
            if len(frames) + frame_count > MAX_IMAGE_FRAMES:
                raise ConversionError(f"合并图片总帧数超过 {MAX_IMAGE_FRAMES} 帧上限")
            for frame in ImageSequence.Iterator(image):
                frames.append(frame.convert("RGB"))
    if not frames:
        raise ConversionError("没有可导出的图片帧")
    frames[0].save(
        target,
        format="PDF",
        resolution=150.0,
        save_all=True,
        append_images=frames[1:],
    )


def _param(params: Mapping[str, str], name: str, default: str) -> str:
    return (params.get(name) or default).strip()


def _int_param(params: Mapping[str, str], name: str, default: int, low: int, high: int) -> int:
    raw = _param(params, name, str(default))
    try:
        value = int(raw)
    except ValueError as error:
        raise InvalidOperationInputError(f"{name} 必须是整数，收到 {raw!r}") from error
    if not low <= value <= high:
        raise InvalidOperationInputError(f"{name} 必须在 {low}–{high} 之间，收到 {value}")
    return value


def add_page_numbers(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """每页底部插入页码。params: position=bottom|top, start=起始页码。"""
    position = _param(params, "position", "bottom")
    if position not in ("bottom", "top"):
        raise InvalidOperationInputError("position 只能是 bottom 或 top")
    start = _int_param(params, "start", 1, 0, 99999)
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        for index, page in enumerate(document):
            rect = page.rect
            y = rect.height - 24 if position == "bottom" else 20
            page.insert_text((rect.width / 2 - 10, y), str(start + index), fontsize=11)
        document.save(str(target), garbage=4, deflate=True)
    finally:
        document.close()


def rotate_pdf(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """旋转全部页面。params: angle=90|180|270。"""
    angle = _int_param(params, "angle", 90, 1, 359)
    if angle % 90 != 0:
        raise InvalidOperationInputError("angle 必须是 90 的倍数")
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        for page in document:
            page.set_rotation((page.rotation + angle) % 360)
        document.save(str(target), garbage=4, deflate=True)
    finally:
        document.close()


def crop_pdf(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """按比例裁剪每页四周。params: left/right/top/bottom=裁掉百分比(0-40)。"""
    edges = {
        name: _int_param(params, name, 0, 0, 40)
        for name in ("left", "right", "top", "bottom")
    }
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        for page in document:
            rect = page.rect
            clip = pymupdf.Rect(
                rect.x0 + rect.width * edges["left"] / 100,
                rect.y0 + rect.height * edges["top"] / 100,
                rect.x1 - rect.width * edges["right"] / 100,
                rect.y1 - rect.height * edges["bottom"] / 100,
            )
            page.set_cropbox(clip)
        document.save(str(target), garbage=4, deflate=True)
    finally:
        document.close()


def encrypt_pdf(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """AES-256 加密。params: user_pw=必需, owner_pw=可选（默认同 user_pw）。"""
    user_pw = params.get("user_pw") or ""
    if not user_pw:
        raise InvalidOperationInputError("加密需要 user_pw 参数")
    owner_pw = params.get("owner_pw") or user_pw
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        document.save(
            str(target),
            garbage=4,
            deflate=True,
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            user_pw=user_pw,
            owner_pw=owner_pw,
        )
    finally:
        document.close()


def decrypt_pdf(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """用密码解锁并保存为无密码副本。params: password=必需。"""
    password = params.get("password") or ""
    if not password:
        raise InvalidOperationInputError("解锁需要 password 参数")
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        if document.needs_pass and not document.authenticate(password):
            raise InvalidOperationInputError("密码错误，无法解锁该 PDF")
        document.save(str(target), garbage=4, deflate=True, encryption=pymupdf.PDF_ENCRYPT_NONE)
    finally:
        document.close()


def redact_pdf(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """从内容层彻底删除指定文本。params: text=逗号分隔的敏感词列表。"""
    raw = params.get("text") or ""
    needles = [item.strip() for item in raw.split(",") if item.strip()]
    if not needles:
        raise InvalidOperationInputError("标记密文需要 text 参数（逗号分隔多个词）")
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        hits = 0
        for page in document:
            for needle in needles:
                for rect in page.search_for(needle):
                    page.add_redact_annot(rect)
                    hits += 1
            if hits:
                page.apply_redactions()
        if not hits:
            raise InvalidOperationInputError("未在文档中找到待删除的文本")
        document.save(str(target), garbage=4, deflate=True)
    finally:
        document.close()


def fill_pdf_form(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """填写 AcroForm 字段。params: fields=JSON 对象（字段名 → 值）。"""
    import json

    raw = params.get("fields") or ""
    if not raw.strip():
        raise InvalidOperationInputError("填写表单需要 fields 参数（JSON 对象）")
    try:
        values = {str(key): str(value) for key, value in json.loads(raw).items()}
    except ValueError as error:
        raise InvalidOperationInputError(f"fields 不是合法 JSON: {error}") from error

    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        matched = 0
        known: set[str] = set()
        for page in document:
            for widget in page.widgets():
                name = str(widget.field_name)
                known.add(name)
                if name in values:
                    widget.field_value = values[name]
                    widget.update()
                    matched += 1
        if not matched:
            raise InvalidOperationInputError(f"字段名不匹配，可用字段：{', '.join(sorted(known))}")
        document.save(str(target), garbage=4, deflate=True)
    finally:
        document.close()


def optimize_pdf(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """精细压缩：清理冗余 + 按档位重采样内嵌图片。params: level=low|medium|high。"""
    level = _param(params, "level", "medium")
    image_params = {
        "low": {"dpi_threshold": 300, "dpi_target": 150, "quality": 85},
        "medium": {"dpi_threshold": 200, "dpi_target": 110, "quality": 70},
        "high": {"dpi_threshold": 150, "dpi_target": 96, "quality": 55},
    }
    if level not in image_params:
        raise InvalidOperationInputError("level 只能是 low / medium / high")
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        document.rewrite_images(**image_params[level])
        document.save(
            str(target),
            garbage=4,
            clean=True,
            deflate=True,
            deflate_images=True,
            deflate_fonts=True,
        )
    finally:
        document.close()


def add_watermark(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """每页叠加文字水印。params: text=水印文字, opacity=透明度百分比。"""
    text = _param(params, "text", "")
    if not text:
        raise InvalidOperationInputError("water mark 需要 text 参数")
    opacity = _int_param(params, "opacity", 15, 1, 100)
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
