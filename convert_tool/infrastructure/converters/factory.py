from __future__ import annotations

import logging

from convert_tool.domain.value_objects import ConversionKey, FileFormat, Quality

from ..external.libreoffice import LibreOfficeRunner
from ..probers import (
    Prober,
    ProbeResult,
    all_of,
    always_available,
    cached_probe,
    dependency_probe,
    libreoffice_probe,
    missing_dependency_reason,
)
from .comic import CbzToPdfConverter
from .contracts import Converter, ScannedPdfFallback
from .data import CsvToJsonConverter, JsonToCsvConverter, JsonToXlsxConverter
from .docx_markup import DocxToHtmlConverter, DocxToMarkdownConverter
from .docx_pdf import DocxToPdfConverter
from .ebook import EpubToHtmlConverter, EpubToMarkdownConverter, EpubToTextConverter
from .image import ImageToPdfConverter
from .image_formats import LOSSLESS_TARGETS, PillowImageConverter
from .image_table import ImageTableToXlsxConverter
from .mail import EmlToHtmlConverter, EmlToMarkdownConverter, EmlToTextConverter
from .markdown_pdf import HtmlToPdfConverter, MarkdownToPdfConverter, TextToPdfConverter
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

# Office 格式转 PDF：WPS / Office 的版式还原更好，用非阻断提示引导，不拦阻本工具。
_OFFICE_PDF_HINT = "WPS / Microsoft Office 另存为 PDF 保真更好；继续用本工具将尽力还原排版"
_OFFICE_PDF_HINT_AVAILABLE = (
    "如需与原文完全一致的版式，可用 WPS / Office 导出；本工具也支持直接转换"
)


def build_converter_registry(
    libreoffice_path: str | None = None,
    *,
    render_zoom: float = 1.6,
    max_pdf_pages: int = 200,
    max_docx_pages: int = 1500,
    max_scanned_docx_pages: int = 500,
    scanned_fallback: ScannedPdfFallback | None = None,
    scanned_pptx_fallback: ScannedPdfFallback | None = None,
    scanned_text_fallback: ScannedPdfFallback | None = None,
    scanned_markdown_fallback: ScannedPdfFallback | None = None,
    ocr_engine=None,
) -> ConverterRegistry:
    libreoffice = LibreOfficeRunner(libreoffice_path)
    if ocr_engine is None:
        # CLI / 脚本直接建注册表时也要能识别表格截图；容器会传入自己的引擎实例。
        from ..ocr.factory import build_runtime_ocr_engine

        ocr_engine = build_runtime_ocr_engine()
    pil = dependency_probe((("PIL",),), missing_dependency_reason("Pillow", "Pillow"))
    heic = dependency_probe(
        (("pillow_heif",),),
        missing_dependency_reason("pillow-heif", "pillow-heif"),
    )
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
        hint: str = "",
        hint_available: str = "",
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
                    hint=hint,
                    hint_available=hint_available,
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

    register(
        ("heic",),
        "pdf",
        ImageToPdfConverter(),
        Quality.HIGH,
        "HEIC → PDF（需 pillow-heif）",
        prober=all_of(pil, heic),
    )
    # 图片格式互转：5 种格式两两互转（20 个方向）；多帧图片输出 ZIP。
    raster_formats = ("png", "jpg", "bmp", "tiff", "webp")
    for source_format in raster_formats:
        for target_format in raster_formats:
            if source_format == target_format:
                continue
            lossless = target_format in LOSSLESS_TARGETS
            register(
                (source_format,),
                target_format,
                PillowImageConverter(target_format),
                Quality.LOSSLESS if lossless else Quality.HIGH,
                f"{source_format.upper()} → {target_format.upper()}"
                + ("（无损）" if lossless else "（有损，质量 90）"),
                prober=pil,
            )
    # HEIC/HEIF 作为输入方向，输出仍复用现有 5 种栅格格式。
    for target_format in raster_formats:
        lossless = target_format in LOSSLESS_TARGETS
        register(
            ("heic",),
            target_format,
            PillowImageConverter(target_format),
            Quality.LOSSLESS if lossless else Quality.HIGH,
            f"HEIC → {target_format.upper()}" + ("（无损）" if lossless else "（有损，质量 90）"),
            prober=heic,
        )

    def image_table_probe() -> ProbeResult:
        status = getattr(ocr_engine, "status", None)
        if status is None:
            return (False, "OCR 引擎未装配")
        if not status.available:
            return (False, status.reason or "OCR 不可用")
        ready, reason = openpyxl()
        return (True, "") if ready else (False, reason)

    image_table = cached_probe(image_table_probe)
    register(
        raster_formats,
        "xlsx",
        ImageTableToXlsxConverter(ocr_engine),
        Quality.BEST_EFFORT,
        "表格截图 → Excel（OCR 重建行列，需清晰正对）",
        prober=image_table,
    )

    register(
        ("heic",),
        "xlsx",
        ImageTableToXlsxConverter(ocr_engine),
        Quality.BEST_EFFORT,
        "HEIC 表格截图 → Excel（OCR 重建行列，需清晰正对）",
        prober=all_of(image_table, heic),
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
        PdfToTextConverter(scanned_text_fallback),
        Quality.HIGH,
        "PDF → 纯文本（扫描件自动 OCR）",
        prober=pymupdf,
    )
    register(
        ("pdf",),
        "md",
        PdfToMarkdownConverter(scanned_markdown_fallback),
        Quality.BEST_EFFORT,
        "PDF → Markdown（保留标题/列表/表格；扫描件自动 OCR）",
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
        PdfToDocxConverter(
            scanned_fallback, max_pages=max_docx_pages, max_scanned_pages=max_scanned_docx_pages
        ),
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
        ("doc", "odt", "rtf", "xls", "xlsx", "ppt", "pptx"),
        "pdf",
        LibreOfficeConverter(libreoffice),
        Quality.HIGH,
        "Office → PDF（LibreOffice）",
        prober=soffice,
        hint=_OFFICE_PDF_HINT,
        hint_available=_OFFICE_PDF_HINT_AVAILABLE,
    )
    register(
        ("html",),
        "pdf",
        HtmlToPdfConverter(libreoffice),
        Quality.BEST_EFFORT,
        "HTML → PDF（有 LibreOffice 时高保真，否则内置 Story 排版）",
        prober=pymupdf,
    )
    register(
        ("txt",),
        "pdf",
        TextToPdfConverter(libreoffice),
        Quality.BEST_EFFORT,
        "纯文本 → PDF（有 LibreOffice 时高保真，否则内置 Story 排版）",
        prober=pymupdf,
    )
    register(
        ("docx",),
        "pdf",
        DocxToPdfConverter(libreoffice),
        Quality.BEST_EFFORT,
        "Word → PDF（无 LibreOffice 时尽力还原排版）",
        prober=docx_pdf,
        hint=_OFFICE_PDF_HINT,
        hint_available=_OFFICE_PDF_HINT_AVAILABLE,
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
        ("docx",),
        "md",
        DocxToMarkdownConverter(),
        Quality.HIGH,
        "Word → Markdown（保留标题/列表/表格）",
        prober=docx,
    )
    register(
        ("docx",),
        "html",
        DocxToHtmlConverter(),
        Quality.HIGH,
        "Word → HTML（保留标题/列表/表格）",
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
        "pdf",
        MarkdownToPdfConverter(),
        Quality.BEST_EFFORT,
        "Markdown → PDF（内置排版，保留文本层；表格尚未解析）",
        prober=pymupdf,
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
    register(
        ("eml",),
        "txt",
        EmlToTextConverter(),
        Quality.HIGH,
        "邮件 → 纯文本（主题/收发件/正文）",
        prober=stdlib,
    )
    register(
        ("eml",),
        "md",
        EmlToMarkdownConverter(),
        Quality.HIGH,
        "邮件 → Markdown",
        prober=stdlib,
    )
    register(
        ("eml",),
        "html",
        EmlToHtmlConverter(),
        Quality.HIGH,
        "邮件 → HTML",
        prober=stdlib,
    )
    register(
        ("epub",),
        "txt",
        EpubToTextConverter(),
        Quality.HIGH,
        "EPUB → 纯文本（按 spine 顺序，无 DRM）",
        prober=stdlib,
    )
    register(
        ("epub",),
        "md",
        EpubToMarkdownConverter(),
        Quality.HIGH,
        "EPUB → Markdown（保留标题与列表）",
        prober=stdlib,
    )
    register(
        ("epub",),
        "html",
        EpubToHtmlConverter(),
        Quality.HIGH,
        "EPUB → HTML（合并章节正文）",
        prober=stdlib,
    )
    register(
        ("cbz",),
        "pdf",
        CbzToPdfConverter(),
        Quality.HIGH,
        "CBZ 漫画 → PDF（按文件名顺序合成）",
        prober=pdf_image,
    )

    logger.debug("converter_registry_built converters=%d", len(registrations))
    return ConverterRegistry(registrations, probers)
