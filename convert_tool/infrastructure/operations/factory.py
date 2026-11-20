from __future__ import annotations

from convert_tool.domain.value_objects import FileFormat, OperationCapability, OperationType

from ..probers import dependency_probe, missing_dependency_reason
from .handlers import (
    add_page_numbers,
    add_watermark,
    compress_pdf,
    crop_pdf,
    images_to_pdf,
    merge_pdfs,
    rotate_pdf,
    split_pdf,
)
from .registry import OperationRegistry

_IMAGE_FORMATS = ("jpg", "png", "webp", "bmp", "tiff", "gif")


def build_operation_registry(storage=None) -> OperationRegistry:
    pymupdf = dependency_probe(
        (("pymupdf",), ("fitz",)),
        missing_dependency_reason("PyMuPDF", "PyMuPDF"),
    )
    pil = dependency_probe((("PIL",),), missing_dependency_reason("Pillow", "Pillow"))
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
        OperationCapability(
            OperationType.ADD_PAGE_NUMBERS,
            "PDF 添加页码",
            "numbered.pdf",
            pdf,
            1,
            1,
            pymupdf_ready,
            pdf_reason,
            ("pdf",),
        ),
        OperationCapability(
            OperationType.ROTATE_PDF,
            "旋转 PDF",
            "rotated.pdf",
            pdf,
            1,
            1,
            pymupdf_ready,
            pdf_reason,
            ("pdf",),
        ),
        OperationCapability(
            OperationType.CROP_PDF,
            "裁剪 PDF",
            "cropped.pdf",
            pdf,
            1,
            1,
            pymupdf_ready,
            pdf_reason,
            ("pdf",),
        ),
        OperationCapability(
            OperationType.ADD_WATERMARK,
            "PDF 加水印",
            "watermarked.pdf",
            pdf,
            1,
            1,
            pymupdf_ready,
            pdf_reason,
            ("pdf",),
        ),
    ]
    handlers = {
        OperationType.MERGE_PDF: merge_pdfs,
        OperationType.SPLIT_PDF: split_pdf,
        OperationType.COMPRESS_PDF: compress_pdf,
        OperationType.IMAGES_TO_PDF: images_to_pdf,
        OperationType.ADD_PAGE_NUMBERS: add_page_numbers,
        OperationType.ROTATE_PDF: rotate_pdf,
        OperationType.CROP_PDF: crop_pdf,
        OperationType.ADD_WATERMARK: add_watermark,
    }
    probers = {
        OperationType.MERGE_PDF: pymupdf,
        OperationType.SPLIT_PDF: pymupdf,
        OperationType.COMPRESS_PDF: pymupdf,
        OperationType.IMAGES_TO_PDF: pil,
        OperationType.ADD_PAGE_NUMBERS: pymupdf,
        OperationType.ROTATE_PDF: pymupdf,
        OperationType.CROP_PDF: pymupdf,
        OperationType.ADD_WATERMARK: pymupdf,
    }
    return OperationRegistry(capabilities, handlers, storage, probers)
