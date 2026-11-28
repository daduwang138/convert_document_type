from __future__ import annotations

import logging

from convert_tool.domain.value_objects import ConversionKey, FileFormat, Quality

from ..external.libreoffice import LibreOfficeRunner
from ..probers import (
    Prober,
    always_available,
    dependency_probe,
    libreoffice_probe,
    missing_dependency_reason,
)
from .contracts import Converter, ScannedPdfFallback
from .data import CsvToJsonConverter, JsonToCsvConverter, JsonToXlsxConverter
from .docx_pdf import DocxToPdfConverter
from .image import ImageToPdfConverter
from .markup import (
    HtmlToTextConverter,
    MarkdownToHtmlConverter,
    MarkdownToTextConverter,
)
from .office import LibreOfficeConverter
from .pdf import PdfToDocxConverter, PdfToImageConverter, PdfToTextConverter
from .pdf_markdown import PdfToMarkdownConverter
from .pdf_pptx import PdfToPptxConverter
from .registry import ConversionRegistration, ConverterRegistry
from .spreadsheet import (
    CsvToXlsxConverter,
    SpreadsheetToCsvConverter,
    SpreadsheetToJsonConverter,
)
from .table import PdfToXlsxConverter
from .text import DocxToTextConverter, TextToDocxConverter

logger = logging.getLogger(__name__)


def build_converter_registry(
    libreoffice_path: str | None = None,
    *,
    render_zoom: float = 1.6,
    max_pdf_pages: int = 200,
    scanned_fallback: ScannedPdfFallback | None = None,
    scanned_pptx_fallback: ScannedPdfFallback | None = None,
) -> ConverterRegistry:
    libreoffice = LibreOfficeRunner(libreoffice_path)
    pil = dependency_probe((("PIL",),), missing_dependency_reason("Pillow", "Pillow"))
    pymupdf = dependency_probe(
        (("pymupdf",), ("fitz",)), missing_dependency_reason("PyMuPDF", "PyMuPDF")
    )
    pdf_image = dependency_probe(
        (("pymupdf", "PIL"), ("fitz", "PIL")),
        missing_dependency_reason("PyMuPDF / Pillow", "PyMuPDF Pillow"),
    )
    pdf_table = dependency_probe(
        (("pymupdf", "openpyxl"), ("fitz", "openpyxl")),
        missing_dependency_reason("PyMuPDF / openpyxl", "PyMuPDF openpyxl"),
    )
    docx = dependency_probe((("docx",),), missing_dependency_reason("python-docx", "python-docx"))
    # docx → pdf：有 LibreOffice 走它，没有则内置渲染，故两者都在才算就绪。
    docx_pdf = dependency_probe(
        (("docx", "pymupdf"), ("docx", "fitz")),
        missing_dependency_reason("python-docx / PyMuPDF", "python-docx PyMuPDF"),
    )
    openpyxl = dependency_probe((("openpyxl",),), missing_dependency_reason("openpyxl", "openpyxl"))
    pdf2docx = dependency_probe((("pdf2docx",),), missing_dependency_reason("pdf2docx", "pdf2docx"))
    pptx = dependency_probe((("pptx",),), missing_dependency_reason("python-pptx", "python-pptx"))
    soffice = libreoffice_probe(libreoffice)
    stdlib = always_available

    registrations: list[ConversionRegistration] = []
    probers: dict[ConversionKey, Prober] = {}

    def register(
        sources: tuple[str, ...],
        target: str,
        converter: Converter,
        quality: Quality,
        label: str,
        available: bool = True,
        reason: str = "",
        *,
        prober: Prober | None = None,
    ) -> None:
        if prober is not None:
            available, reason = prober()
        for source in sources:
            key = ConversionKey(FileFormat(source), FileFormat(target))
            registrations.append(
                ConversionRegistration(
                    key=key,
                    converter=converter,
                    quality=quality,
                    label=label,
                    available=available,
                    reason=reason,
                )
            )
            if prober is not None:
                probers[key] = prober

    register(
        ("jpg", "png", "webp", "bmp", "tiff", "gif"),
        "pdf",
        ImageToPdfConverter(),
        Quality.HIGH,
        "图片 → PDF",
        prober=pil,
    )
    image_converter = PdfToImageConverter(zoom=render_zoom, max_pages=max_pdf_pages)
    register(
        ("pdf",),
        "png",
        image_converter,
        Quality.HIGH,
        "PDF → PNG 图片（单页得 PNG，多页自动打包 ZIP）",
        prober=pdf_image,
    )
    register(
        ("pdf",),
        "tiff",
        image_converter,
        Quality.HIGH,
        "PDF 全部页 → 多页 TIFF",
        prober=pdf_image,
    )
    register(
        ("pdf",),
        "txt",
        PdfToTextConverter(),
        Quality.HIGH,
        "PDF → 纯文本",
        prober=pymupdf,
    )
    register(
        ("pdf",),
        "md",
        PdfToMarkdownConverter(),
        Quality.BEST_EFFORT,
        "PDF → Markdown（保留标题、列表与表格结构）",
        prober=pymupdf,
    )
    register(
        ("pdf",),
        "xlsx",
        PdfToXlsxConverter(),
        Quality.HIGH,
        "PDF 表格 → Excel（线框/无框，跨页合并，多表分 sheet）",
        prober=pdf_table,
    )
    register(
        ("pdf",),
        "docx",
        PdfToDocxConverter(scanned_fallback),
        Quality.BEST_EFFORT,
        "PDF → Word（尽力还原排版，复杂表格/公式可能失真）",
        prober=pdf2docx,
    )
    register(
        ("pdf",),
        "pptx",
        PdfToPptxConverter(scanned_pptx_fallback, max_pages=max_pdf_pages),
        Quality.BEST_EFFORT,
        "PDF → PPT（每页文本还原为可编辑文本框）",
        prober=pptx,
    )
    register(
        ("doc", "odt", "rtf", "xls", "xlsx", "ppt", "pptx", "txt", "html"),
        "pdf",
        LibreOfficeConverter(libreoffice),
        Quality.HIGH,
        "Office / 文本 → PDF（LibreOffice）",
        prober=soffice,
    )
    register(
        ("docx",),
        "pdf",
        DocxToPdfConverter(libreoffice),
        Quality.BEST_EFFORT,
        "Word → PDF（无 LibreOffice 时尽力还原排版）",
        prober=docx_pdf,
    )
    register(
        ("docx",),
        "txt",
        DocxToTextConverter(),
        Quality.HIGH,
        "Word → 纯文本",
        prober=docx,
    )
    register(
        ("txt", "md"),
        "docx",
        TextToDocxConverter(),
        Quality.HIGH,
        "文本 / Markdown → Word",
        prober=docx,
    )
    register(
        ("xlsx",),
        "csv",
        SpreadsheetToCsvConverter(),
        Quality.HIGH,
        "Excel → CSV",
        prober=openpyxl,
    )
    register(
        ("xlsx",),
        "json",
        SpreadsheetToJsonConverter(),
        Quality.HIGH,
        "Excel → JSON",
        prober=openpyxl,
    )
    register(
        ("csv",),
        "xlsx",
        CsvToXlsxConverter(),
        Quality.HIGH,
        "CSV → Excel",
        prober=openpyxl,
    )
    register(
        ("json",),
        "xlsx",
        JsonToXlsxConverter(),
        Quality.HIGH,
        "JSON → Excel",
        prober=openpyxl,
    )
    register(
        ("json",),
        "csv",
        JsonToCsvConverter(),
        Quality.HIGH,
        "JSON → CSV",
        prober=stdlib,
    )
    register(
        ("csv",),
        "json",
        CsvToJsonConverter(),
        Quality.HIGH,
        "CSV → JSON（首行为表头）",
        prober=stdlib,
    )
    register(
        ("md",),
        "html",
        MarkdownToHtmlConverter(),
        Quality.HIGH,
        "Markdown → HTML",
        prober=stdlib,
    )
    register(
        ("md",),
        "txt",
        MarkdownToTextConverter(),
        Quality.HIGH,
        "Markdown → 纯文本",
        prober=stdlib,
    )
    register(
        ("html",),
        "txt",
        HtmlToTextConverter(),
        Quality.HIGH,
        "HTML → 纯文本",
        prober=stdlib,
    )

    logger.debug("converter_registry_built converters=%d", len(registrations))
    return ConverterRegistry(registrations, probers)
