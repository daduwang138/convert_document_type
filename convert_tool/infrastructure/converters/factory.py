from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from convert_tool.domain.value_objects import ConversionKey, FileFormat, Quality

from ..external.libreoffice import LibreOfficeRunner
from ..external.office_com import OfficeComRunner
from ..external.office_engine import OfficeEngine
from ..external.office_messages import OFFICE_PDF_UNAVAILABLE
from ..probers import (
    Prober,
    ProbeResult,
    all_of,
    always_available,
    cached_probe,
    dependency_probe,
    missing_dependency_reason,
)
from .comic import CbzToPdfConverter
from .contracts import Converter, ScannedPdfFallback
from .data import (
    CsvToJsonConverter,
    JsonToCsvConverter,
    JsonToXlsxConverter,
    JsonToYamlConverter,
    XmlToJsonConverter,
    XmlToYamlConverter,
    YamlToCsvConverter,
    YamlToJsonConverter,
    YamlToXlsxConverter,
)
from .docx_markup import DocxToHtmlConverter, DocxToMarkdownConverter
from .docx_pdf import DocxToPdfConverter
from .ebook import EpubToHtmlConverter, EpubToMarkdownConverter, EpubToTextConverter
from .image import ImageToPdfConverter
from .image_formats import LOSSLESS_TARGETS, PillowImageConverter
from .image_table import ImageTableToXlsxConverter
from .input_guard import SourceCheckedConverter
from .mail import EmlToHtmlConverter, EmlToMarkdownConverter, EmlToTextConverter
from .markdown_ast import MarkdownToJsonConverter, MarkdownToLatexConverter
from .markdown_pdf import HtmlToPdfConverter, MarkdownToPdfConverter, TextToPdfConverter
from .markup import (
    HtmlToTextConverter,
    MarkdownToHtmlConverter,
    MarkdownToTextConverter,
)
from .odf import OdpToPptxConverter, OdsToCsvConverter, OdsToXlsxConverter
from .odt_pdf import OdtToPdfConverter
from .office import LibreOfficeConverter
from .office_image import OfficeToImageConverter, SpreadsheetToImageConverter
from .pdf import PdfToDocxConverter, PdfToImageConverter, PdfToTextConverter
from .pdf_html import PdfToHtmlConverter
from .pdf_markdown import PdfToMarkdownConverter
from .pdf_pptx import PdfToPptxConverter
from .pdf_rtf import PdfToRtfConverter
from .pdf_xml import PdfToXmlConverter
from .registry import ConversionRegistration, ConverterRegistry
from .spreadsheet import (
    CsvToXlsxConverter,
    SpreadsheetToCsvConverter,
    SpreadsheetToJsonConverter,
)
from .spreadsheet_html import SpreadsheetToHtmlConverter
from .spreadsheet_xml import SpreadsheetToXmlConverter
from .table import PdfToXlsxConverter
from .text import DocxToTextConverter, TextToDocxConverter

logger = logging.getLogger(__name__)

# Office 格式转 PDF：优先本机 WPS / Office 导出（版式与原文一致），其次 LibreOffice，
# 都没有才退回内置排版。提示语用于告诉用户当前走的是哪条路。
_OFFICE_PDF_HINT = "优先调用本机 WPS / Microsoft Office 导出 PDF；未安装时用内置排版尽力还原"
_OFFICE_PDF_HINT_AVAILABLE = "已检测到本机 WPS / Office，导出由它完成，版式与原文一致"
# docx→pdf 永远可用（内置排版兜底），"是否真的由 Office 导出"要到运行时才知道，
# 所以这里只描述两条路，不宣称检测结果。
_OFFICE_PDF_HINT_EITHER = (
    "有 WPS / Microsoft Office / LibreOffice 时由它导出（版式与原文一致），否则内置排版尽力还原"
)


@dataclass(frozen=True)
class ConverterOptions:
    """注册表装配的可调项。

    集中成对象而不是散成关键字参数：新增一个配置项只需改这里与组合根，
    不必同时改函数签名和所有调用点。
    """

    render_zoom: float = 1.6
    max_image_pages: int = 2000
    jpeg_quality: int = 90
    jp2_lossless: bool = True
    pdf_html_mode: str = "semantic"
    pdf_markup_engine: str = "classic"
    spreadsheet_xml_mode: str = "spreadsheetml"
    max_pptx_pages: int = 2000
    max_docx_pages: int = 1500
    max_scanned_docx_pages: int = 500


class _RegistryDraft:
    """收集注册项与 prober：统一包上 SourceCheckedConverter 并登记。"""

    def __init__(
        self,
        registrations: list[ConversionRegistration],
        probers: dict[ConversionKey, Prober],
    ) -> None:
        self.registrations = registrations
        self.probers = probers

    def register(
        self,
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
        checked = SourceCheckedConverter(converter)
        for source in sources:
            key = ConversionKey(FileFormat(source), FileFormat(target))
            self.registrations.append(
                ConversionRegistration(
                    key=key,
                    converter=checked,
                    quality=quality,
                    label=label,
                    available=available,
                    reason=reason,
                    hint=hint,
                    hint_available=hint_available,
                )
            )
            if prober is not None:
                self.probers[key] = prober


@dataclass
class _RegistryEnv:
    draft: _RegistryDraft
    pil: Prober
    heic: Prober
    avif: Prober
    heic_encode: Prober
    raw: Prober
    pymupdf: Prober
    pdf_image: Prober
    pdf_table: Prober
    docx: Prober
    docx_pdf: Prober
    openpyxl: Prober
    yaml_probe: Prober
    yaml_xlsx: Prober
    pdf2docx: Prober
    pptx: Prober
    stdlib: Prober
    libreoffice: LibreOfficeRunner
    office_engine: OfficeEngine
    ocr_engine: Any
    scanned_fallback: ScannedPdfFallback | None
    scanned_pptx_fallback: ScannedPdfFallback | None
    scanned_text_fallback: ScannedPdfFallback | None
    scanned_markdown_fallback: ScannedPdfFallback | None
    scanned_html_fallback: ScannedPdfFallback | None
    office_pdf_prober: Callable[[str], Prober]
    render_zoom: float
    max_image_pages: int
    jpeg_quality: int
    jp2_lossless: bool
    pdf_html_mode: str
    pdf_markup_engine: str
    spreadsheet_xml_mode: str
    max_pptx_pages: int
    max_docx_pages: int
    max_scanned_docx_pages: int


def _register_image_converters(env: _RegistryEnv) -> None:
    register = env.draft.register
    pil, heic, avif, heic_encode = env.pil, env.heic, env.avif, env.heic_encode
    raw, pdf_image = env.raw, env.pdf_image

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
    register(
        ("avif",),
        "pdf",
        ImageToPdfConverter(),
        Quality.HIGH,
        "AVIF → PDF（需 Pillow AVIF 支持）",
        prober=all_of(pil, pdf_image, avif),
    )
    # 图片格式互转：PNG/JPG/BMP/TIFF/WebP/GIF/ICO/AVIF/HEIC 两两互转（72 个方向）；
    # 多帧图片输出 ZIP（多页 TIFF、GIF/WebP/AVIF/HEIC 为原生多帧）。
    image_formats = ("png", "jpg", "bmp", "tiff", "webp", "gif", "ico", "avif", "heic")
    for source_format in image_formats:
        for target_format in image_formats:
            if source_format == target_format:
                continue
            lossless = target_format in LOSSLESS_TARGETS
            probers_required = [pil]
            if "heic" in (source_format, target_format):
                probers_required.append(heic)
            if "avif" in (source_format, target_format):
                probers_required.append(avif)
            if target_format == "heic":
                probers_required.append(heic_encode)
            register(
                (source_format,),
                target_format,
                PillowImageConverter(target_format),
                Quality.LOSSLESS if lossless else Quality.HIGH,
                f"{source_format.upper()} → {target_format.upper()}"
                + ("（无损）" if lossless else "（有损，质量 90）"),
                prober=all_of(*probers_required),
            )
    # PSD 只导出合并后的合成图（Pillow 读取 image data，不解析图层）。
    for target_format in image_formats:
        lossless = target_format in LOSSLESS_TARGETS
        probers_required = [pil]
        if target_format == "heic":
            probers_required.append(heic_encode)
        if target_format == "avif":
            probers_required.append(avif)
        register(
            ("psd",),
            target_format,
            PillowImageConverter(target_format),
            Quality.LOSSLESS if lossless else Quality.HIGH,
            f"PSD → {target_format.upper()}（合并图）"
            + ("（无损）" if lossless else "（有损，质量 90）"),
            prober=all_of(*probers_required),
        )
    register(
        ("psd",),
        "pdf",
        ImageToPdfConverter(),
        Quality.HIGH,
        "PSD → PDF（合并图）",
        prober=all_of(pil, pdf_image),
    )
    # 相机 RAW（CR2/CR3/NEF/ARW/DNG 等，可选依赖 rawpy/LibRaw）：只读，
    # 输出全尺寸 sRGB 8-bit，属于解码渲染结果，全部按高保真而非无损计。
    for target_format in image_formats:
        probers_required = [pil, raw]
        if target_format == "heic":
            probers_required.append(heic_encode)
        if target_format == "avif":
            probers_required.append(avif)
        register(
            ("raw",),
            target_format,
            PillowImageConverter(target_format),
            Quality.HIGH,
            f"RAW → {target_format.upper()}（相机 RAW 解码，需 rawpy）",
            prober=all_of(*probers_required),
        )
    register(
        ("raw",),
        "pdf",
        ImageToPdfConverter(),
        Quality.HIGH,
        "RAW → PDF（相机 RAW 解码，需 rawpy）",
        prober=all_of(pil, pdf_image, raw),
    )


def _register_table_image_converters(env: _RegistryEnv) -> None:
    register = env.draft.register
    ocr_engine = env.ocr_engine
    openpyxl = env.openpyxl
    heic = env.heic

    def image_table_probe() -> ProbeResult:
        status = getattr(ocr_engine, "status", None)
        if status is None:
            return (False, "OCR 引擎未装配")
        if not status.available:
            return (False, status.reason or "OCR 不可用")
        ready, reason = openpyxl()
        return (True, "") if ready else (False, reason)

    image_table = cached_probe(image_table_probe)
    table_image_formats = ("png", "jpg", "bmp", "tiff", "webp")
    register(
        table_image_formats,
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


def _register_pdf_converters(env: _RegistryEnv) -> None:
    register = env.draft.register
    ocr_engine = env.ocr_engine
    pdf_image = env.pdf_image
    office_engine = env.office_engine
    docx_pdf = env.docx_pdf
    office_pdf_prober = env.office_pdf_prober
    pymupdf = env.pymupdf
    pdf_table = env.pdf_table
    pdf_html_mode = env.pdf_html_mode
    pdf_markup_engine = env.pdf_markup_engine
    pdf2docx = env.pdf2docx
    pptx = env.pptx
    render_zoom = env.render_zoom
    max_image_pages = env.max_image_pages
    jpeg_quality = env.jpeg_quality
    jp2_lossless = env.jp2_lossless
    max_docx_pages = env.max_docx_pages
    max_pptx_pages = env.max_pptx_pages
    max_scanned_docx_pages = env.max_scanned_docx_pages
    scanned_fallback = env.scanned_fallback
    scanned_pptx_fallback = env.scanned_pptx_fallback
    scanned_text_fallback = env.scanned_text_fallback
    scanned_markdown_fallback = env.scanned_markdown_fallback

    image_converter = PdfToImageConverter(
        zoom=render_zoom,
        max_pages=max_image_pages,
        jpeg_quality=jpeg_quality,
        jp2_lossless=jp2_lossless,
    )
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
        "jpg",
        image_converter,
        Quality.HIGH,
        "PDF → JPEG 图片（质量 90、4:4:4；多页自动打包 ZIP）",
        prober=pdf_image,
    )
    register(
        ("pdf",),
        "jp2",
        image_converter,
        Quality.LOSSLESS,
        "PDF → JPEG 2000 图片（默认无损；多页自动打包 ZIP）",
        prober=pdf_image,
    )

    # Word / Excel / PPT → 图片：先排版成 PDF（Office/LibreOffice 优先）再逐页渲染。
    office_image = OfficeToImageConverter(DocxToPdfConverter(office_engine), image_converter)
    for image_target in ("png", "jpg"):
        register(
            ("docx",),
            image_target,
            office_image,
            Quality.BEST_EFFORT,
            f"Word → {image_target.upper()} 图片（优先 WPS/Office，否则内置排版，版式可能有差异）",
            prober=docx_pdf,
            hint=_OFFICE_PDF_HINT_EITHER,
        )
        register(
            ("pptx", "ppt"),
            image_target,
            SpreadsheetToImageConverter(
                LibreOfficeConverter(office_engine), image_converter, office_engine
            ),
            Quality.HIGH,
            f"PPT → {image_target.upper()} 图片（需本机 WPS/Office 或 LibreOffice，按页出图）",
            prober=office_pdf_prober("pptx"),
            hint=_OFFICE_PDF_HINT,
            hint_available=_OFFICE_PDF_HINT_AVAILABLE,
        )
        register(
            ("xlsx", "xls"),
            image_target,
            SpreadsheetToImageConverter(
                LibreOfficeConverter(office_engine), image_converter, office_engine
            ),
            Quality.HIGH,
            f"Excel → {image_target.upper()} 图片（需本机 WPS/Office 或 LibreOffice，按打印区域出图）",
            prober=office_pdf_prober("xlsx"),
            hint=_OFFICE_PDF_HINT,
            hint_available=_OFFICE_PDF_HINT_AVAILABLE,
        )
    register(
        ("pdf",),
        "txt",
        PdfToTextConverter(scanned_text_fallback),
        Quality.HIGH,
        "PDF → 纯文本（按空间阅读顺序排列文本块，扫描件自动 OCR）",
        prober=pymupdf,
    )
    register(
        ("pdf",),
        "md",
        PdfToMarkdownConverter(scanned_markdown_fallback, pdf_markup_engine),
        Quality.BEST_EFFORT,
        "PDF → Markdown（保留标题/列表/表格与内嵌图片；扫描件自动 OCR）",
        prober=pymupdf,
    )
    register(
        ("pdf",),
        "xlsx",
        PdfToXlsxConverter(ocr_engine),
        Quality.HIGH,
        "PDF 表格 → Excel（线框/无框，扫描件自动 OCR，跨页合并，多表分 sheet）",
        prober=pdf_table,
    )
    register(
        ("pdf",),
        "html",
        PdfToHtmlConverter(pdf_html_mode, pdf_markup_engine, env.scanned_html_fallback),
        Quality.HIGH,
        "PDF → HTML（语义模式：段落/标题/列表/真表格/内嵌图片，可选中可检索；"
        "CONVERT_PDF_HTML_MODE=fixed 切绝对定位保真模式）",
        prober=pymupdf,
    )
    register(
        ("pdf",),
        "xml",
        PdfToXmlConverter(),
        Quality.HIGH,
        "PDF → 结构 XML（页面/标题/段落/列表/表格/内嵌图片 + pt 坐标，与 PDF → HTML 同一套块判定）",
        prober=pymupdf,
    )
    register(
        ("pdf",),
        "rtf",
        PdfToRtfConverter(),
        Quality.BEST_EFFORT,
        "PDF → RTF（有 WPS / Office 时经 Word 另存，版式保真；否则内置写出器只保留文本）",
        prober=pymupdf,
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
        PdfToPptxConverter(scanned_pptx_fallback, max_pages=max_pptx_pages),
        Quality.BEST_EFFORT,
        "PDF → PPT（按源页尺寸逐行可编辑文本框，保留字号/颜色/字体；图片与矢量作为无字背景保留）",
        prober=pptx,
    )


def _register_office_converters(env: _RegistryEnv) -> None:
    register = env.draft.register
    office_pdf_prober = env.office_pdf_prober
    office_engine = env.office_engine
    docx_pdf = env.docx_pdf
    libreoffice = env.libreoffice
    pymupdf = env.pymupdf
    docx = env.docx

    register(
        ("doc", "rtf"),
        "pdf",
        LibreOfficeConverter(office_engine),
        Quality.HIGH,
        "Office → PDF（LibreOffice / WPS / Office）",
        prober=office_pdf_prober("doc"),
        hint=_OFFICE_PDF_HINT,
        hint_available=_OFFICE_PDF_HINT_AVAILABLE,
    )
    register(
        ("odt",),
        "pdf",
        OdtToPdfConverter(office_engine),
        Quality.BEST_EFFORT,
        "ODT → PDF（有 LibreOffice / Word 走它，否则内置排版，保留标题/列表/表格/内嵌图片）",
        prober=docx_pdf,
        hint=_OFFICE_PDF_HINT_EITHER,
    )
    register(
        ("xls", "xlsx"),
        "pdf",
        LibreOfficeConverter(office_engine),
        Quality.HIGH,
        "Office → PDF（LibreOffice / WPS / Office）",
        prober=office_pdf_prober("xlsx"),
        hint=_OFFICE_PDF_HINT,
        hint_available=_OFFICE_PDF_HINT_AVAILABLE,
    )
    register(
        ("ppt", "pptx"),
        "pdf",
        LibreOfficeConverter(office_engine),
        Quality.HIGH,
        "Office → PDF（LibreOffice / WPS / Office）",
        prober=office_pdf_prober("pptx"),
        hint=_OFFICE_PDF_HINT,
        hint_available=_OFFICE_PDF_HINT_AVAILABLE,
    )
    register(
        ("html",),
        "pdf",
        HtmlToPdfConverter(libreoffice),
        Quality.BEST_EFFORT,
        "HTML → PDF（有 LibreOffice 时高保真，否则内置 Story 排版，支持本地相对图片与链接）",
        prober=pymupdf,
    )
    register(
        ("txt",),
        "pdf",
        TextToPdfConverter(libreoffice),
        Quality.BEST_EFFORT,
        "纯文本 → PDF（有 LibreOffice 时高保真，否则内置 Story 排版，按空行分段）",
        prober=pymupdf,
    )
    register(
        ("docx",),
        "pdf",
        DocxToPdfConverter(office_engine),
        Quality.BEST_EFFORT,
        "Word → PDF（优先 WPS/Office/LibreOffice，否则内置排版，保留文本/表格/列表/内嵌图片）",
        prober=docx_pdf,
        hint=_OFFICE_PDF_HINT_EITHER,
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
        "Word → Markdown（保留标题/列表/表格/超链接/内嵌图片）",
        prober=docx,
    )
    register(
        ("docx",),
        "html",
        DocxToHtmlConverter(),
        Quality.HIGH,
        "Word → HTML（保留标题/列表/表格/超链接/内嵌图片）",
        prober=docx,
    )
    register(
        ("txt", "md"),
        "docx",
        TextToDocxConverter(),
        Quality.HIGH,
        "文本 / Markdown → Word（标题/列表/表格/代码块/引用/链接/公式）",
        prober=docx,
    )


def _register_data_text_converters(env: _RegistryEnv) -> None:
    register = env.draft.register
    openpyxl = env.openpyxl
    stdlib = env.stdlib
    pptx = env.pptx
    yaml_probe = env.yaml_probe
    yaml_xlsx = env.yaml_xlsx
    pymupdf = env.pymupdf
    pdf_image = env.pdf_image
    spreadsheet_xml_mode = env.spreadsheet_xml_mode

    register(
        ("ods",),
        "xlsx",
        OdsToXlsxConverter(),
        Quality.HIGH,
        "OpenDocument 表格 → Excel（保留多工作表、数值类型与合并单元格）",
        prober=openpyxl,
    )
    register(
        ("ods",),
        "csv",
        OdsToCsvConverter(),
        Quality.HIGH,
        "OpenDocument 表格 → CSV（单表格式，导出第一张工作表）",
        prober=stdlib,
    )
    register(
        ("odp",),
        "pptx",
        OdpToPptxConverter(),
        Quality.BEST_EFFORT,
        "OpenDocument 演示 → PPT（按源页尺寸输出可编辑文本框与内嵌图片，保留段落文字与表格行；动画不做）",
        prober=pptx,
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
        "tsv",
        SpreadsheetToCsvConverter(),
        Quality.HIGH,
        "Excel → TSV（制表符分隔，单工作表）",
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
        ("xlsx",),
        "html",
        SpreadsheetToHtmlConverter(),
        Quality.HIGH,
        "Excel → HTML（合并单元格/列宽行高/字体填充边框，多 sheet 带导航）",
        prober=openpyxl,
    )
    register(
        ("xlsx",),
        "xml",
        SpreadsheetToXmlConverter(spreadsheet_xml_mode),
        Quality.HIGH,
        "Excel → XML（默认 SpreadsheetML 2003，Excel / WPS 可直接打开；"
        "CONVERT_SPREADSHEET_XML_MODE=structure 输出带单元格坐标的结构树）",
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
        ("tsv",),
        "xlsx",
        CsvToXlsxConverter(),
        Quality.HIGH,
        "TSV → Excel（制表符分隔文本）",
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
        ("json",),
        "tsv",
        JsonToCsvConverter(),
        Quality.HIGH,
        "JSON → TSV（制表符分隔）",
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
        ("tsv",),
        "json",
        CsvToJsonConverter(),
        Quality.HIGH,
        "TSV → JSON（首行为表头，制表符分隔）",
        prober=stdlib,
    )
    register(
        ("json",),
        "yaml",
        JsonToYamlConverter(),
        Quality.HIGH,
        "JSON → YAML（UTF-8、保留字段顺序）",
        prober=yaml_probe,
    )
    register(
        ("yaml",),
        "json",
        YamlToJsonConverter(),
        Quality.HIGH,
        "YAML → JSON（safe_load，拒绝自定义对象标签）",
        prober=yaml_probe,
    )
    register(
        ("yaml",),
        "csv",
        YamlToCsvConverter(),
        Quality.HIGH,
        "YAML → CSV（对象数组/二维数组/键值对象表格化）",
        prober=yaml_probe,
    )
    register(
        ("yaml",),
        "xlsx",
        YamlToXlsxConverter(),
        Quality.HIGH,
        "YAML → Excel（对象数组/二维数组/键值对象表格化）",
        prober=yaml_xlsx,
    )
    register(
        ("xml",),
        "json",
        XmlToJsonConverter(),
        Quality.HIGH,
        "通用 XML → JSON（属性加 @ 前缀，同名子元素聚合为数组，保留命名空间）",
        prober=stdlib,
    )
    register(
        ("xml",),
        "yaml",
        XmlToYamlConverter(),
        Quality.HIGH,
        "通用 XML → YAML（属性加 @ 前缀，同名子元素聚合为数组，保留命名空间）",
        prober=yaml_probe,
    )
    register(
        ("md",),
        "pdf",
        MarkdownToPdfConverter(),
        Quality.BEST_EFFORT,
        "Markdown → PDF（内置排版，保留文本层与链接；支持表格/代码块/引用/数学块/本地图片）",
        prober=pymupdf,
    )
    register(
        ("md",),
        "html",
        MarkdownToHtmlConverter(),
        Quality.HIGH,
        "Markdown → HTML（CommonMark/GFM：嵌套列表/表格/删除线/标题/链接图片 title/硬换行；行内公式与安全转义）",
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
        ("md",),
        "json",
        MarkdownToJsonConverter(),
        Quality.HIGH,
        "Markdown → JSON 结构树（标题/段落/列表/代码/表格/公式，带源码行号）",
        prober=stdlib,
    )
    register(
        ("md",),
        "latex",
        MarkdownToLatexConverter(),
        Quality.HIGH,
        "Markdown → LaTeX 源文件（含中文用 ctexart，公式原样透传）",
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
        "EPUB → Markdown（保留标题/列表/强调/链接与内嵌图片）",
        prober=stdlib,
    )
    register(
        ("epub",),
        "html",
        EpubToHtmlConverter(),
        Quality.HIGH,
        "EPUB → HTML（合并章节正文，内嵌图片 data URI，去除脚本/事件属性/危险链接）",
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


def build_converter_registry(
    libreoffice_path: str | None = None,
    *,
    options: ConverterOptions | None = None,
    scanned_fallback: ScannedPdfFallback | None = None,
    scanned_pptx_fallback: ScannedPdfFallback | None = None,
    scanned_text_fallback: ScannedPdfFallback | None = None,
    scanned_markdown_fallback: ScannedPdfFallback | None = None,
    scanned_html_fallback: ScannedPdfFallback | None = None,
    ocr_engine=None,
) -> ConverterRegistry:
    opts = options or ConverterOptions()
    render_zoom = opts.render_zoom
    max_image_pages = opts.max_image_pages
    jpeg_quality = opts.jpeg_quality
    jp2_lossless = opts.jp2_lossless
    pdf_html_mode = opts.pdf_html_mode
    pdf_markup_engine = opts.pdf_markup_engine
    spreadsheet_xml_mode = opts.spreadsheet_xml_mode
    max_pptx_pages = opts.max_pptx_pages
    max_docx_pages = opts.max_docx_pages
    max_scanned_docx_pages = opts.max_scanned_docx_pages

    libreoffice = LibreOfficeRunner(libreoffice_path)
    office_engine = OfficeEngine(libreoffice, OfficeComRunner())
    if ocr_engine is None:
        # CLI / 脚本直接建注册表时也要能识别表格截图；容器会传入自己的引擎实例。
        from ..ocr.factory import build_runtime_ocr_engine

        ocr_engine = build_runtime_ocr_engine()
    pil = dependency_probe((("PIL",),), missing_dependency_reason("Pillow", "Pillow"))
    heic = dependency_probe(
        (("pillow_heif",),),
        missing_dependency_reason("pillow-heif", "pillow-heif"),
    )

    def heic_encode_probe() -> ProbeResult:
        from ..image_support import heif_encoder_available

        available, reason = heic()
        if not available:
            return False, reason
        if heif_encoder_available():
            return True, ""
        return False, "当前 pillow-heif 未内置 HEIC 编码器（需要 libheif x265）"

    heic_encode = cached_probe(heic_encode_probe)

    def avif_probe() -> ProbeResult:
        try:
            from PIL import features

            if features.check("avif"):
                return True, ""
        except Exception:
            pass
        return False, "当前 Pillow 不含 AVIF 支持（需要 Pillow >= 11.3 且内置 libavif）"

    avif = cached_probe(avif_probe)
    raw = dependency_probe(
        (("rawpy",),),
        missing_dependency_reason("rawpy", "rawpy（相机 RAW 解码）"),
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
    yaml_probe = dependency_probe((("yaml",),), missing_dependency_reason("PyYAML", "PyYAML"))
    yaml_xlsx = dependency_probe(
        (("yaml", "openpyxl"),), missing_dependency_reason("PyYAML / openpyxl", "PyYAML openpyxl")
    )
    pdf2docx = dependency_probe((("pdf2docx",),), missing_dependency_reason("pdf2docx", "pdf2docx"))
    pptx = dependency_probe((("pptx",),), missing_dependency_reason("python-pptx", "python-pptx"))

    def office_pdf_prober(source_format: str) -> Prober:
        """Office → PDF 的就绪判定：LibreOffice 或本机 Office / WPS 任一可用即可。"""

        def probe() -> ProbeResult:
            office_engine.libreoffice.refresh()
            office_engine.com.refresh()
            if office_engine.libreoffice.configured_invalid and not office_engine.com.available:
                return (
                    False,
                    "配置的 LIBREOFFICE_PATH 无效（文件不存在），且未检测到 WPS / Microsoft Office。"
                    + OFFICE_PDF_UNAVAILABLE,
                )
            if office_engine.supports(FileFormat(source_format)):
                return (True, "")
            return (False, OFFICE_PDF_UNAVAILABLE)

        return cached_probe(probe)

    stdlib = always_available

    registrations: list[ConversionRegistration] = []
    probers: dict[ConversionKey, Prober] = {}

    draft = _RegistryDraft(registrations, probers)
    env = _RegistryEnv(
        draft=draft,
        pil=pil,
        heic=heic,
        avif=avif,
        heic_encode=heic_encode,
        raw=raw,
        pymupdf=pymupdf,
        pdf_image=pdf_image,
        pdf_table=pdf_table,
        docx=docx,
        docx_pdf=docx_pdf,
        openpyxl=openpyxl,
        yaml_probe=yaml_probe,
        yaml_xlsx=yaml_xlsx,
        pdf2docx=pdf2docx,
        pptx=pptx,
        stdlib=stdlib,
        libreoffice=libreoffice,
        office_engine=office_engine,
        ocr_engine=ocr_engine,
        scanned_fallback=scanned_fallback,
        scanned_pptx_fallback=scanned_pptx_fallback,
        scanned_text_fallback=scanned_text_fallback,
        scanned_markdown_fallback=scanned_markdown_fallback,
        scanned_html_fallback=scanned_html_fallback,
        office_pdf_prober=office_pdf_prober,
        render_zoom=render_zoom,
        max_image_pages=max_image_pages,
        jpeg_quality=jpeg_quality,
        jp2_lossless=jp2_lossless,
        pdf_html_mode=pdf_html_mode,
        pdf_markup_engine=pdf_markup_engine,
        spreadsheet_xml_mode=spreadsheet_xml_mode,
        max_pptx_pages=max_pptx_pages,
        max_docx_pages=max_docx_pages,
        max_scanned_docx_pages=max_scanned_docx_pages,
    )
    _register_image_converters(env)
    _register_table_image_converters(env)
    _register_pdf_converters(env)
    _register_office_converters(env)
    _register_data_text_converters(env)
    logger.debug("converter_registry_built converters=%d", len(registrations))
    return ConverterRegistry(registrations, probers)
