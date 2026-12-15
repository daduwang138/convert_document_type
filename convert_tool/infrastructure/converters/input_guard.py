"""把第三方库对损坏/空输入抛出的原生异常翻译成带文件名的中文 ConversionError。

原始异常（PIL 的 ``UnidentifiedImageError``、PyMuPDF 的 ``EmptyFileError``）带着
服务器上的临时路径且是英文，直接冒到任务失败信息里既难看又泄露路径。转换器入口
统一用这里的上下文管理器或装饰器包一层；已经是 DomainError 的（含取消信号）原样放行。
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any, cast

import pymupdf
from PIL import Image as _PILImage

from convert_tool.domain.exceptions import ConversionError, DomainError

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
