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
import zipfile
from collections.abc import Mapping, Sequence
from pathlib import Path

from convert_tool.domain.exceptions import ConversionError, InvalidOperationInputError
from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

_pymupdf = load_pymupdf

_OFFICE_SUITE = ("doc", "docx", "ppt", "pptx", "xls", "xlsx", "odt", "ods", "rtf")
_IMAGES = ("jpg", "png", "bmp", "tiff", "webp", "gif", "heic", "avif", "psd")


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
    options = dict(params or {})
    keep_bookmarks = str(options.get("bookmark", "on")).strip().lower() not in (
        "off",
        "0",
        "false",
        "no",
    )
    with tempfile.TemporaryDirectory(prefix="convert-merge-") as raw:
        _merge_to_pdf(sources, target, Path(raw), keep_bookmarks)


def merge_documents_images(
    sources: Sequence[Path], target: Path, params: Mapping[str, str] | None = None
) -> None:
    """混合合并 + 逐页出图：每页一张 PNG/JPG，打包成 ZIP（`page_001.png`）。

    与 `merge_documents` 共用同一套规范化与合并逻辑，只在落盘这一步换成栅格化，
    所以两者的页序、页数、页面尺寸完全一致。

    params：
    - `format`：`png`（默认，无损）/ `jpg`
    - `dpi`：栅格化分辨率，默认 150，夹在 72–600
    - `quality`：JPG 质量，默认 88（仅 jpg 生效）
    """
    options = dict(params or {})
    image_format = str(options.get("format", "png")).strip().lower()
    if image_format in ("jpeg", "jpg"):
        image_format, ext = "jpg", "jpg"
    else:
        image_format, ext = "png", "png"
    dpi = min(600, max(72, int(options.get("dpi", 150) or 150)))
    quality = min(100, max(30, int(options.get("quality", 88) or 88)))
    pymupdf = _pymupdf()
    with tempfile.TemporaryDirectory(prefix="convert-merge-img-") as raw:
        work = Path(raw)
        merged_path = work / "merged.pdf"
        _merge_to_pdf(sources, merged_path, work, False)
        document = pymupdf.open(str(merged_path))
        try:
            if document.page_count == 0:
                raise ConversionError("合并后没有可导出的页面")
            with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
                for index in range(document.page_count):
                    pixmap = document[index].get_pixmap(dpi=dpi, alpha=False)
                    name = f"page_{index + 1:03d}.{ext}"
                    if image_format == "jpg":
                        archive.writestr(name, pixmap.tobytes("jpeg", jpg_quality=quality))
                    else:
                        archive.writestr(name, pixmap.tobytes("png"))
        finally:
            document.close()


def _merge_to_pdf(
    sources: Sequence[Path], target: Path, workdir: Path, keep_bookmarks: bool
) -> None:
    """混合合并的公共实现：规范化 → 顺序并入 → 写书签 → 落盘。"""
    if not sources:
        raise InvalidOperationInputError("混合合并至少需要 1 个文件")
    pymupdf = _pymupdf()
    prepared = _normalized_pdfs(sources, workdir)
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


# ---------------------------------------------------------------- Word 真合并

_WORD_EXTENSIONS = ("docx", "doc", "rtf", "odt", "wps")
# Word 的 wdFormatXMLDocument（.docx）
_WD_FORMAT_DOCX = 16


def _to_docx(source: Path, target: Path) -> None:
    """非 docx 的 Word 家族先转成 docx，才能走 OPC 级拼装。"""
    if source.suffix.lower() == ".odt":
        # WPS COM 打开 .odt 会挂起；ODT 走内置解析（与 odt→pdf 同一套），不依赖 Office。
        from convert_tool.infrastructure.converters.odt_pdf import odt_to_docx

        odt_to_docx(source).save(str(target))
        return
    from convert_tool.infrastructure.external.office_com import OfficeComRunner

    com = OfficeComRunner()
    if not com.supports(FileFormat("word")):
        raise ConversionError(
            f"{source.name} 需要 Microsoft Office / WPS 才能参与 Word 真合并"
            "（.doc / .rtf / .odt 必须先转成 .docx）"
        )
    com.save_as(source, target, "word", _WD_FORMAT_DOCX)


def merge_word_documents(
    sources: Sequence[Path], target: Path, params: Mapping[str, str] | None = None
) -> None:
    """Word 真合并：拼成一份 .docx，保留各自样式、图片、页眉页脚，来源之间分页。

    与「混合合并」的区别：这里产出的是**可继续编辑的 Word**，而不是拍平成 PDF。
    分节属性（如某个来源是横版）按来源保留；页眉页脚以第一份为准（OPC 拼装的固有限制），
    需要各自页眉时请改用「混合合并」输出 PDF。
    """
    from convert_tool.infrastructure.converters.docx_chunks import merge_docx

    if len(sources) < 1:
        raise InvalidOperationInputError("Word 真合并至少需要 1 个文件")
    for source in sources:
        suffix = source.suffix.lstrip(".").lower()
        if suffix not in _WORD_EXTENSIONS:
            raise InvalidOperationInputError(
                f"{source.name} 不是 Word 文档：Word 真合并只收 "
                + " / ".join("." + item for item in _WORD_EXTENSIONS)
                + "；混合来源请用「混合合并」"
            )
    with tempfile.TemporaryDirectory(prefix="convert-wordmerge-") as raw:
        workdir = Path(raw)
        parts: list[Path] = []
        for index, source in enumerate(sources):
            if source.suffix.lower() == ".docx":
                parts.append(source)
                continue
            converted = workdir / f"{index:03d}.docx"
            _to_docx(source, converted)
            parts.append(converted)
        merge_docx(parts, target)


# ---------------------------------------------------------------- PPT 真合并

# PowerPoint 的 ppSaveAsOpenXMLPresentation
_PP_FORMAT_PPTX = 24


def _ppt_script(sources: Sequence[Path], target: Path, progid: str) -> str:
    steps = []
    for index, source in enumerate(sources):
        quoted = str(source.resolve()).replace("'", "''")
        if index == 0:
            steps.append(f"$pres = $app.Presentations.Open('{quoted}', $true, $false, $false)")
        else:
            # InsertFromFile 的 SlideStart/SlideEnd 不接受 -1（会报 E_INVALIDARG），
            # 必须先读一下待插入文件的页数，再显式指定 1..N。
            steps.append(
                f"$tmp = $app.Presentations.Open('{quoted}', $true, $false, $false); "
                "$total = $tmp.Slides.Count; $tmp.Close(); "
                "$count = $pres.Slides.Count; "
                f"$pres.Slides.InsertFromFile('{quoted}', $count, 1, $total) | Out-Null"
            )
    target_quoted = str(target.resolve()).replace("'", "''")
    body = "\n  ".join(steps)
    # PowerPoint 的 Application.Visible 不允许设为 $false（会抛 HRESULT），
    # 只能把窗口最小化，并用 WithWindow=$false 打开演示文稿，避免弹窗打断用户。
    return f"""$ErrorActionPreference = 'Stop'
$app = New-Object -ComObject {progid}
try {{
  $app.Visible = $true
  try {{ $app.WindowState = 2 }} catch {{}}
  $app.DisplayAlerts = 1
  {body}
  $pres.SaveAs('{target_quoted}', {_PP_FORMAT_PPTX})
  $pres.Close()
}} finally {{ try {{ $app.Quit() }} catch {{}} }}
if (-not (Test-Path '{target_quoted}')) {{ throw 'PowerPoint 未生成合并文件' }}
"""


def merge_presentations(
    sources: Sequence[Path], target: Path, params: Mapping[str, str] | None = None
) -> None:
    """PPT 真合并：把每份文件的全部幻灯片按顺序插进第一份，输出 .pptx。

    走 PowerPoint 的 `Slides.InsertFromFile`，母版/主题保持第一份的，插入页会沿用
    各自原设计（PowerPoint 会自动带入所需版式）；WPS 演示同样注册了同名对象模型。
    """
    import subprocess
    import uuid

    from convert_tool.infrastructure.external.office_com import _PROGIDS, _progid_registered

    if len(sources) < 1:
        raise InvalidOperationInputError("PPT 真合并至少需要 1 个文件")
    for source in sources:
        if source.suffix.lstrip(".").lower() not in ("pptx", "ppt"):
            raise InvalidOperationInputError(
                f"{source.name} 不是 PPT：PPT 真合并只收 .pptx / .ppt；混合来源请用「混合合并」"
            )
    progid = next((item for item in _PROGIDS["ppt"] if _progid_registered(item)), None)
    if progid is None:
        raise ConversionError(
            "PPT 真合并需要本机安装 Microsoft PowerPoint 或 WPS 演示"
            "（要把各份幻灯片插进同一份演示文稿）；未安装时请改用「混合合并」输出 PDF"
        )
    script = _ppt_script(sources, target, progid)
    script_path = target.parent / f".ppt_merge_{uuid.uuid4().hex[:8]}.ps1"
    script_path.write_text(script, encoding="utf-8-sig")
    try:
        completed = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(script_path),
            ],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=600,
            check=False,
        )
        if not (target.exists() and target.stat().st_size > 0):
            detail = ""
            for line in (completed.stderr or completed.stdout or "").splitlines():
                if line.strip():
                    detail = line.strip()[:300]
                    break
            raise ConversionError("PPT 合并失败" + (f"：{detail}" if detail else ""))
    finally:
        script_path.unlink(missing_ok=True)
