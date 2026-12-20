"""把第三方库对损坏/空输入抛出的原生异常翻译成带文件名的中文 ConversionError。

原始异常（PIL 的 ``UnidentifiedImageError``、PyMuPDF 的 ``EmptyFileError``、
python-docx / openpyxl 的 ``PackageNotFoundError`` / ``BadZipFile``）带着服务器上的
临时路径且是英文，直接冒到任务失败信息里既难看又泄露路径。转换器入口统一用这里的
上下文管理器、装饰器或加载器包一层；已经是 DomainError 的（含取消信号）原样放行。
"""

from __future__ import annotations

import functools
import zipfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast

import pymupdf
from PIL import Image as _PILImage

from convert_tool.domain.exceptions import ConversionError, DomainError

from .contracts import ConversionContext, Converter

# 只翻译文件/解码类异常，避免把转换器自身的编程错误（KeyError/AttributeError/NameError 等）
# 伪装成“文件损坏”。PyMuPDF 的绑定层错误（FzErrorBase）与高层错误（RuntimeError）
# 是两条独立继承链，都要纳入。
_DATA_ERRORS = (
    OSError,
    ValueError,
    RuntimeError,
    EOFError,
    SyntaxError,
    _PILImage.DecompressionBombError,
    pymupdf.mupdf.FzErrorBase,
)

_PDF_BROKEN_HINTS = (
    "cannot open",
    "cannot recognize",
    "format error",
    "broken",
    "not a pdf",
    "no such file",
    "failed to open",
    "syntax error",
)


@contextmanager
def image_errors(path: Path) -> Iterator[None]:
    """图片解码/重编码阶段的原生异常 → 中文业务错误。"""
    try:
        yield
    except DomainError:
        raise
    except FileNotFoundError as error:
        raise ConversionError(f"图片文件不存在：{path.name}") from error
    except _DATA_ERRORS as error:
        raise ConversionError(
            f"无法读取图片「{path.name}」：文件为空、已损坏或不是有效的图片"
        ) from error


@contextmanager
def pdf_errors(path: Path) -> Iterator[None]:
    """PDF 打开/渲染阶段的原生异常 → 中文业务错误。"""
    try:
        yield
    except DomainError:
        raise
    except FileNotFoundError as error:
        raise ConversionError(f"PDF 文件不存在：{path.name}") from error
    except _DATA_ERRORS as error:
        try:
            empty = path.is_file() and path.stat().st_size == 0
        except OSError:
            empty = False
        if empty:
            raise ConversionError(f"PDF 文件为空「{path.name}」") from error
        message = str(error).lower()
        if any(hint in message for hint in _PDF_BROKEN_HINTS):
            raise ConversionError(
                f"无法打开 PDF「{path.name}」：文件可能已损坏或不是有效的 PDF"
            ) from error
        detail = str(error).replace(str(path), path.name)[:120]
        raise ConversionError(f"PDF 转换失败「{path.name}」：{detail}") from error


def guard_pdf[F: Callable[..., Any]](method: F) -> F:
    """装饰转换器 ``convert(self, context)``：整段包在 :func:`pdf_errors` 里。"""

    @functools.wraps(method)
    def wrapper(self: Any, context: Any, *args: Any, **kwargs: Any) -> Any:
        with pdf_errors(context.source_path):
            return method(self, context, *args, **kwargs)

    return cast(F, wrapper)


def guard_image[F: Callable[..., Any]](method: F) -> F:
    """装饰转换器 ``convert(self, context)``：整段包在 :func:`image_errors` 里。"""

    @functools.wraps(method)
    def wrapper(self: Any, context: Any, *args: Any, **kwargs: Any) -> Any:
        with image_errors(context.source_path):
            return method(self, context, *args, **kwargs)

    return cast(F, wrapper)


_OOXML_KINDS = {
    "docx": ("Word", "Word 文档", ".docx"),
    "xlsx": ("Excel", "Excel 表格", ".xlsx"),
    "pptx": ("PowerPoint", "PowerPoint 演示文稿", ".pptx"),
}

# 压缩包解压上限：上传大小约束的是压缩包本身，高压缩比文件（zip bomb）能用很小
# 体积膨胀出数 GB 内存/磁盘。条目数、解压总量、压缩比三道闸；总量取「绝对上限」
# 与「归档体积 × 倍率（下限 16 MiB）」的较小值，避免误伤正常的图片/文档容器。
MAX_ARCHIVE_ENTRIES = 20_000
MAX_ARCHIVE_TOTAL_BYTES = 1024**3
MAX_ARCHIVE_RATIO = 100
ARCHIVE_RATIO_FLOOR_BYTES = 16 * 1024**2


def check_archive_limits(archive: zipfile.ZipFile, path: Path, label: str) -> None:
    """条目数或解压后总体积超限时拒绝（防 zip bomb）。只读中央目录，不解压。"""
    infos = archive.infolist()
    if len(infos) > MAX_ARCHIVE_ENTRIES:
        raise ConversionError(
            f"{label}「{path.name}」包含 {len(infos)} 个条目，超过上限 {MAX_ARCHIVE_ENTRIES}"
        )
    total = sum(info.file_size for info in infos)
    try:
        archive_size = path.stat().st_size
    except OSError:
        archive_size = 0
    ratio_cap = max(archive_size * MAX_ARCHIVE_RATIO, ARCHIVE_RATIO_FLOOR_BYTES)
    allowed = min(MAX_ARCHIVE_TOTAL_BYTES, ratio_cap)
    if total > allowed:
        raise ConversionError(
            f"{label}「{path.name}」解压后约 {total // (1024 * 1024)} MB，"
            f"超过允许上限 {allowed // (1024 * 1024)} MB（疑似压缩炸弹）"
        )


def check_archive_file_limits(path: Path, label: str) -> None:
    """打开 zip 检查上限；损坏包不在这里报错，交给调用方的损坏翻译逻辑。"""
    try:
        with zipfile.ZipFile(path) as archive:
            check_archive_limits(archive, path, label)
    except (zipfile.BadZipFile, OSError):
        return


class SourceCheckedConverter:
    """注册表统一包装：进入任何转换器前先确认源文件还在、OOXML 容器未损坏。

    坏 OOXML 提前拦住，避免送进 WPS / Office COM 后弹窗、超时或返回带临时路径的英文报错。
    """

    def __init__(self, inner: Converter) -> None:
        self._inner = inner

    def convert(self, context: ConversionContext) -> str | None:
        path = context.source_path
        if not path.is_file():
            raise ConversionError(f"源文件不存在或已被删除：{path.name}")
        kinds = _OOXML_KINDS.get(context.key.source.value)
        if kinds is not None:
            kind, label, extension = kinds
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            if size == 0:
                raise ConversionError(f"{kind} 文件为空：{path.name}")
            try:
                archive = zipfile.ZipFile(path)
            except (zipfile.BadZipFile, OSError):
                raise ConversionError(
                    f"无法读取 {label}「{path.name}」：文件已损坏或不是有效的 {extension}"
                ) from None
            with archive:
                check_archive_limits(archive, path, kind)
        return self._inner.convert(context)


def container_error(
    kind: str,
    label: str,
    path: Path,
    extension: str,
    error: BaseException,
) -> ConversionError:
    """生成损坏/空/缺失容器文件的统一中文错误（不回显第三方库的临时路径）。"""
    if isinstance(error, FileNotFoundError) or not path.exists():
        return ConversionError(f"{kind} 文件不存在：{path.name}")
    try:
        empty = path.is_file() and path.stat().st_size == 0
    except OSError:
        empty = False
    if empty:
        return ConversionError(f"{kind} 文件为空：{path.name}")
    return ConversionError(f"无法读取 {label}「{path.name}」：文件已损坏或不是有效的 {extension}")


def load_docx_document(path: Path) -> Any:
    """打开 docx；缺失/空/损坏/非 zip 容器统一转成中文 ConversionError。"""
    from docx import Document
    from docx.opc.exceptions import PackageNotFoundError

    if not path.is_file():
        raise ConversionError(f"Word 文件不存在：{path.name}")
    check_archive_file_limits(path, "Word 文档")
    try:
        return Document(str(path))
    except (
        OSError,
        ValueError,
        KeyError,
        SyntaxError,
        zipfile.BadZipFile,
        PackageNotFoundError,
    ) as error:
        raise container_error("Word", "Word 文档", path, ".docx", error) from error


def load_spreadsheet(path: Path, **kwargs: Any) -> Any:
    """打开 xlsx；缺失/空/损坏/非 zip 容器统一转成中文 ConversionError。"""
    from openpyxl import load_workbook
    from openpyxl.utils.exceptions import InvalidFileException

    if not path.is_file():
        raise ConversionError(f"Excel 文件不存在：{path.name}")
    check_archive_file_limits(path, "Excel 表格")
    try:
        return load_workbook(path, **kwargs)
    except (
        OSError,
        ValueError,
        KeyError,
        SyntaxError,
        zipfile.BadZipFile,
        InvalidFileException,
    ) as error:
        raise container_error("Excel", "Excel 表格", path, ".xlsx", error) from error
