from __future__ import annotations

from convert_tool.domain.value_objects import FileFormat, OperationCapability, OperationType

from ..probers import DependencyProber, missing_dependency_reason
from .handlers import compress_pdf, images_to_pdf, merge_pdfs, split_pdf
from .registry import OperationRegistry

_IMAGE_FORMATS = ("jpg", "png", "webp", "bmp", "tiff", "gif")


def build_operation_registry(storage=None) -> OperationRegistry:
    pymupdf = DependencyProber(
        (("pymupdf",), ("fitz",)),
        missing_dependency_reason("PyMuPDF", "PyMuPDF"),
    )
    pil = DependencyProber((("PIL",),), missing_dependency_reason("Pillow", "Pillow"))
    pymupdf_ready, pdf_reason = pymupdf()
    pil_ready, image_reason = pil()
    pdf = FileFormat("pdf")
    archive = FileFormat("zip")

    capabilities = [
        OperationCapability(
            OperationType.MERGE_PDF,
            "合并多个 PDF",
            "merged.pdf",
            pdf,
            2,
            None,
            pymupdf_ready,
            pdf_reason,
            ("pdf",),
        ),
        OperationCapability(
            OperationType.SPLIT_PDF,
            "拆分 PDF 为逐页 ZIP",
            "split_pages.zip",
            archive,
            1,
            1,
            pymupdf_ready,
            pdf_reason,
            ("pdf",),
        ),
        OperationCapability(
            OperationType.COMPRESS_PDF,
            "压缩 PDF",
            "compressed.pdf",
            pdf,
            1,
            1,
            pymupdf_ready,
            pdf_reason,
            ("pdf",),
        ),
        OperationCapability(
            OperationType.IMAGES_TO_PDF,
            "多张图片合并为 PDF",
            "images.pdf",
            pdf,
            1,
            None,
            pil_ready,
            image_reason,
            _IMAGE_FORMATS,
        ),
    ]
    handlers = {
        OperationType.MERGE_PDF: merge_pdfs,
        OperationType.SPLIT_PDF: split_pdf,
        OperationType.COMPRESS_PDF: compress_pdf,
        OperationType.IMAGES_TO_PDF: images_to_pdf,
    }
    probers = {
        OperationType.MERGE_PDF: pymupdf,
        OperationType.SPLIT_PDF: pymupdf,
        OperationType.COMPRESS_PDF: pymupdf,
        OperationType.IMAGES_TO_PDF: pil,
    }
    return OperationRegistry(capabilities, handlers, storage, probers)
