from __future__ import annotations

from importlib.util import find_spec

from convert_tool.domain.value_objects import FileFormat, OperationCapability, OperationType

from .handlers import compress_pdf, images_to_pdf, merge_pdfs, split_pdf
from .registry import OperationRegistry

_IMAGE_FORMATS = ("jpg", "png", "webp", "bmp", "tiff", "gif")


def _available(module: str) -> bool:
    try:
        return find_spec(module) is not None
    except (ImportError, ValueError, AttributeError):
        return False


def _missing(package: str, install: str) -> str:
    return f"缺少依赖 {package}，请执行: pip install {install}"


def build_operation_registry(storage=None) -> OperationRegistry:
    pymupdf_ready = _available("pymupdf") or _available("fitz")
    pil_ready = _available("PIL")
    pdf = FileFormat("pdf")
    archive = FileFormat("zip")
    pdf_reason = "" if pymupdf_ready else _missing("PyMuPDF", "PyMuPDF")
    image_reason = "" if pil_ready else _missing("Pillow", "Pillow")

    capabilities = [
        OperationCapability(
            OperationType.MERGE_PDF, "合并多个 PDF", "merged.pdf", pdf,
            2, None, pymupdf_ready, pdf_reason, ("pdf",),
        ),
        OperationCapability(
            OperationType.SPLIT_PDF, "拆分 PDF 为逐页 ZIP", "split_pages.zip", archive,
            1, 1, pymupdf_ready, pdf_reason, ("pdf",),
        ),
        OperationCapability(
            OperationType.COMPRESS_PDF, "压缩 PDF", "compressed.pdf", pdf,
            1, 1, pymupdf_ready, pdf_reason, ("pdf",),
        ),
        OperationCapability(
            OperationType.IMAGES_TO_PDF, "多张图片合并为 PDF", "images.pdf", pdf,
            1, None, pil_ready, image_reason, _IMAGE_FORMATS,
        ),
    ]
    handlers = {
        OperationType.MERGE_PDF: merge_pdfs,
        OperationType.SPLIT_PDF: split_pdf,
        OperationType.COMPRESS_PDF: compress_pdf,
        OperationType.IMAGES_TO_PDF: images_to_pdf,
    }
    return OperationRegistry(capabilities, handlers, storage)
