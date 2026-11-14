from __future__ import annotations

from importlib.util import find_spec

from convert_tool.domain.value_objects import ConversionKey, FileFormat, Quality

from ..external.libreoffice import LibreOfficeRunner
from .contracts import Converter
from .image import ImageToPdfConverter
from .office import LibreOfficeConverter
from .pdf import PdfToDocxConverter, PdfToImageConverter, PdfToTextConverter
from .registry import ConversionRegistration, ConverterRegistry
from .spreadsheet import (
    CsvToXlsxConverter,
    SpreadsheetToCsvConverter,
    SpreadsheetToJsonConverter,
)
from .table import PdfToXlsxConverter
from .text import DocxToTextConverter, TextToDocxConverter


def _available(module: str) -> bool:
    try:
        return find_spec(module) is not None
    except (ImportError, ValueError, AttributeError):
        return False


def _missing(package: str, install: str) -> str:
    return f"缺少依赖 {package}，请执行: pip install {install}"


def build_converter_registry(
    libreoffice_path: str | None = None,
    *,
    render_zoom: float = 1.6,
    max_pdf_pages: int = 200,
) -> ConverterRegistry:
    libreoffice = LibreOfficeRunner(libreoffice_path)
    pil_ready = _available("PIL")
    pymupdf_ready = _available("pymupdf") or _available("fitz")
    docx_ready = _available("docx")
    openpyxl_ready = _available("openpyxl")
    pdf2docx_ready = _available("pdf2docx")

    registrations: list[ConversionRegistration] = []

    def register(
        sources: tuple[str, ...],
        target: str,
        converter: Converter,
        quality: Quality,
        label: str,
        available: bool = True,
        reason: str = "",
    ) -> None:
        for source in sources:
            registrations.append(
                ConversionRegistration(
                    key=ConversionKey(FileFormat(source), FileFormat(target)),
                    converter=converter,
                    quality=quality,
                    label=label,
                    available=available,
                    reason=reason,
                )
            )

    register(
        ("jpg", "png", "webp", "bmp", "tiff", "gif"), "pdf",
        ImageToPdfConverter(), Quality.HIGH, "图片 → PDF",
        pil_ready, _missing("Pillow", "Pillow"),
    )
    pdf_image_ready = pymupdf_ready and pil_ready
    pdf_image_reason = "" if pdf_image_ready else _missing("PyMuPDF / Pillow", "PyMuPDF Pillow")
    image_converter = PdfToImageConverter(zoom=render_zoom, max_pages=max_pdf_pages)
    register(
        ("pdf",), "png", image_converter, Quality.HIGH, "PDF 首页 → PNG",
        pdf_image_ready, pdf_image_reason,
    )
    register(
        ("pdf",), "tiff", image_converter, Quality.HIGH, "PDF 全部页 → 多页 TIFF",
        pdf_image_ready, pdf_image_reason,
    )
    register(
        ("pdf",), "txt", PdfToTextConverter(), Quality.HIGH, "PDF → 纯文本",
        pymupdf_ready, _missing("PyMuPDF", "PyMuPDF"),
    )
    pdf_table_ready = pymupdf_ready and openpyxl_ready
    register(
        ("pdf",), "xlsx", PdfToXlsxConverter(), Quality.HIGH,
        "PDF 线框表格 → Excel（多表分 sheet）",
        pdf_table_ready, _missing("PyMuPDF / openpyxl", "PyMuPDF openpyxl"),
    )
    register(
        ("pdf",), "docx", PdfToDocxConverter(), Quality.BEST_EFFORT,
        "PDF → Word（尽力还原排版，复杂表格/公式可能失真）",
        pdf2docx_ready, _missing("pdf2docx", "pdf2docx"),
    )
    libreoffice_reason = (
        "配置的 LIBREOFFICE_PATH 无效（文件不存在），请检查路径"
        if libreoffice.configured_invalid
        else "未检测到 LibreOffice，请安装后启动，或通过环境变量 LIBREOFFICE_PATH 指定 soffice 路径"
    )
    register(
        ("doc", "docx", "odt", "rtf", "xls", "xlsx", "ppt", "pptx", "txt", "html"), "pdf",
        LibreOfficeConverter(libreoffice), Quality.HIGH, "Office / 文本 → PDF（LibreOffice）",
        libreoffice.available,
        libreoffice_reason,
    )
    register(
        ("docx",), "txt", DocxToTextConverter(), Quality.HIGH, "Word → 纯文本",
        docx_ready, _missing("python-docx", "python-docx"),
    )
    register(
        ("txt", "md"), "docx", TextToDocxConverter(), Quality.HIGH, "文本 / Markdown → Word",
        docx_ready, _missing("python-docx", "python-docx"),
    )
    register(
        ("xlsx",), "csv", SpreadsheetToCsvConverter(), Quality.HIGH, "Excel → CSV",
        openpyxl_ready, _missing("openpyxl", "openpyxl"),
    )
    register(
        ("xlsx",), "json", SpreadsheetToJsonConverter(), Quality.HIGH, "Excel → JSON",
        openpyxl_ready, _missing("openpyxl", "openpyxl"),
    )
    register(
        ("csv",), "xlsx", CsvToXlsxConverter(), Quality.HIGH, "CSV → Excel",
        openpyxl_ready, _missing("openpyxl", "openpyxl"),
    )

    return ConverterRegistry(registrations)
