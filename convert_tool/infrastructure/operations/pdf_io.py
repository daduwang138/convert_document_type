"""文档操作统一 PDF 打开入口。

把 PyMuPDF 对损坏文件的底层异常翻译成业务错误，避免向用户暴露内部存储路径；
同时清理异常 traceback 与文档对象，避免 Windows 上残留文件句柄。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from convert_tool.domain.exceptions import DomainError, InvalidOperationInputError
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

from .source_names import source_display_name


def _data_errors(pymupdf: Any) -> tuple[type[BaseException], ...]:
    return (
        OSError,
        ValueError,
        RuntimeError,
        EOFError,
        SyntaxError,
        pymupdf.mupdf.FzErrorBase,
    )


def _clear_tracebacks(error: BaseException) -> None:
    error.__traceback__ = None
    context = error.__context__
    while context is not None:
        context.__traceback__ = None
        context = context.__context__


def open_pdf_document(path: Path, *, label: str | None = None) -> Any:
    """打开 PDF；仅翻译打开阶段的底层异常，调用方负责 close。"""
    pymupdf = load_pymupdf()
    display = label or source_display_name(path)
    try:
        return pymupdf.open(str(path))
    except _data_errors(pymupdf) as error:
        _clear_tracebacks(error)
        raise InvalidOperationInputError(
            f"无法打开 PDF「{display}」：文件可能已损坏或不是有效的 PDF"
        ) from error


@contextmanager
def open_pdf(path: Path, *, label: str | None = None) -> Iterator[Any]:
    pymupdf = load_pymupdf()
    display = label or source_display_name(path)
    document = None
    try:
        document = pymupdf.open(str(path))
        yield document
    except DomainError:
        raise
    except _data_errors(pymupdf) as error:
        _clear_tracebacks(error)
        if document is not None:
            try:
                document.close()
            except Exception:
                pass
            document = None
        raise InvalidOperationInputError(
            f"无法打开 PDF「{display}」：文件可能已损坏或不是有效的 PDF"
        ) from error
    finally:
        if document is not None:
            document.close()
