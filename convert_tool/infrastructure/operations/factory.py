from __future__ import annotations

import logging
from dataclasses import dataclass, replace

from convert_tool.domain.value_objects import FileFormat, OperationCapability, OperationType

from ..external.ghostscript import GhostscriptRunner
from ..probers import Prober, dependency_probe, missing_dependency_reason
from .annotations_ops import export_annotations
from .compare import generate_outline, pdf_compare
from .edit_content import edit_pdf_content
from .extraction_ops import classify_archive, extract_fields, invoice_ledger
from .merge import (
    image_collage,
    merge_documents,
    merge_documents_images,
    merge_presentations,
    merge_word_documents,
)
from .optimize import pdf_optimize
from .pages import (
    add_page_numbers,
    add_watermark,
    crop_pdf,
    images_to_pdf,
    manage_pages,
    rotate_pdf,
    split_pdf,
)
from .registry import OperationHandler, OperationRegistry
from .security import content_cleanup, edit_pdf_text, fill_pdf_form, pdf_password

logger = logging.getLogger(__name__)

_IMAGE_FORMATS = ("jpg", "png", "webp", "bmp", "tiff", "gif", "heic")

# 界面下拉框的分组依据；未列出的归入"其他"。
_OPERATION_CATEGORIES: dict[OperationType, str] = {
    OperationType.MANAGE_PAGES: "页面与版面",
    OperationType.SPLIT_PDF: "页面与版面",
    OperationType.ROTATE_PDF: "页面与版面",
    OperationType.CROP_PDF: "页面与版面",
    OperationType.ADD_PAGE_NUMBERS: "页面与版面",
    OperationType.ADD_WATERMARK: "页面与版面",
    OperationType.IMAGES_TO_PDF: "页面与版面",
    OperationType.MERGE_DOCUMENTS: "页面与版面",
    OperationType.MERGE_DOCUMENTS_IMAGES: "页面与版面",
    OperationType.MERGE_WORD: "页面与版面",
    OperationType.MERGE_PRESENTATION: "页面与版面",
    OperationType.IMAGE_COLLAGE: "图片处理",
    OperationType.PDF_OPTIMIZE: "压缩与归档",
    OperationType.PDF_PASSWORD: "安全与表单",
    OperationType.CONTENT_CLEANUP: "安全与表单",
    OperationType.FILL_PDF_FORM: "安全与表单",
    OperationType.PDF_EDIT_TEXT: "内容编辑",
    OperationType.PDF_EDIT_CONTENT: "内容编辑",
    OperationType.PDF_ANNOTATIONS: "内容编辑",
    OperationType.PDF_COMPARE: "比较与分析",
    OperationType.PDF_OUTLINE: "比较与分析",
    OperationType.EXTRACT_FIELDS: "数据抽取",
    OperationType.INVOICE_LEDGER: "数据抽取",
    OperationType.CLASSIFY_ARCHIVE: "数据抽取",
}


@dataclass(frozen=True)
class _ProbeStatus:
    pymupdf: Prober
    pymupdf_ready: bool
    pdf_reason: str
    pil: Prober
    pil_ready: bool
    image_reason: str
    openpyxl: Prober
    xlsx_ready: bool
    xlsx_reason: str
    docx: Prober
    docx_ready: bool
    docx_reason: str
    pptx: Prober
    pptx_ready: bool
    pptx_reason: str


def _load_probes() -> _ProbeStatus:
    pymupdf = dependency_probe(
        (("pymupdf",), ("fitz",)),
        missing_dependency_reason("PyMuPDF", "PyMuPDF"),
    )
    pil = dependency_probe((("PIL",),), missing_dependency_reason("Pillow", "Pillow"))
    openpyxl = dependency_probe((("openpyxl",),), missing_dependency_reason("openpyxl", "openpyxl"))
    docx = dependency_probe((("docx",),), missing_dependency_reason("python-docx", "python-docx"))
    pptx = dependency_probe((("pptx",),), missing_dependency_reason("python-pptx", "python-pptx"))
    pymupdf_ready, pdf_reason = pymupdf()
    pil_ready, image_reason = pil()
    xlsx_ready, xlsx_reason = openpyxl()
    docx_ready, docx_reason = docx()
    pptx_ready, pptx_reason = pptx()
    return _ProbeStatus(
        pymupdf=pymupdf,
        pymupdf_ready=pymupdf_ready,
        pdf_reason=pdf_reason,
        pil=pil,
        pil_ready=pil_ready,
        image_reason=image_reason,
        openpyxl=openpyxl,
        xlsx_ready=xlsx_ready,
        xlsx_reason=xlsx_reason,
        docx=docx,
        docx_ready=docx_ready,
        docx_reason=docx_reason,
        pptx=pptx,
        pptx_ready=pptx_ready,
        pptx_reason=pptx_reason,
    )


def _build_capabilities(status: _ProbeStatus) -> list[OperationCapability]:
    pymupdf_ready, pdf_reason = status.pymupdf_ready, status.pdf_reason
    pil_ready, image_reason = status.pil_ready, status.image_reason
    xlsx_ready, xlsx_reason = status.xlsx_ready, status.xlsx_reason
    docx_ready, docx_reason = status.docx_ready, status.docx_reason
    pptx_ready, pptx_reason = status.pptx_ready, status.pptx_reason
    pdf = FileFormat("pdf")
    archive = FileFormat("zip")
    markdown = FileFormat("md")
    json_format = FileFormat("json")
    spreadsheet = FileFormat("xlsx")
    capabilities = [
        OperationCapability(
            OperationType.MANAGE_PAGES,
            "页面管理（合并/删除/提取/重排/插空白页/清空白页/N-up/海报打印/自动纠偏/书签）",
            "managed.pdf",
            pdf,
            1,
            None,
            pymupdf_ready,
            pdf_reason,
            ("pdf",),
        ),
        OperationCapability(
            OperationType.SPLIT_PDF,
            "拆分 PDF 为逐页 ZIP",
            "pages.zip",
            archive,
            1,
            1,
            pymupdf_ready,
            pdf_reason,
            ("pdf",),
        ),
        OperationCapability(
            OperationType.ROTATE_PDF,
            "旋转页面（90/180/270）",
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
            "按百分比裁剪四边",
            "cropped.pdf",
            pdf,
            1,
            1,
            pymupdf_ready,
            pdf_reason,
            ("pdf",),
        ),
        OperationCapability(
            OperationType.ADD_PAGE_NUMBERS,
            "添加页码",
            "numbered.pdf",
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
        OperationCapability(
            OperationType.IMAGES_TO_PDF,
            "多张图片合并为 PDF",
            "merged_images.pdf",
            pdf,
            1,
            None,
            pil_ready,
            image_reason,
            _IMAGE_FORMATS,
        ),
        OperationCapability(
            OperationType.MERGE_DOCUMENTS,
            "混合合并（Word/PPT/Excel/图片/PDF → 一份 PDF，每份一个书签）",
            "merged.pdf",
            pdf,
            1,
            None,
            pymupdf_ready,
            pdf_reason,
            ("pdf", "docx", "doc", "pptx", "ppt", "xlsx", "xls", "odt", "rtf") + _IMAGE_FORMATS,
        ),
        OperationCapability(
            OperationType.MERGE_DOCUMENTS_IMAGES,
            "混合合并 → 图片（同一套页序，每页一张 PNG/JPG，打包 ZIP）",
            "merged_images.zip",
            FileFormat("zip"),
            1,
            None,
            pymupdf_ready,
            pdf_reason,
            ("pdf", "docx", "doc", "pptx", "ppt", "xlsx", "xls", "odt", "rtf") + _IMAGE_FORMATS,
        ),
        OperationCapability(
            OperationType.MERGE_WORD,
            "Word 真合并（多份 .docx/.doc/.rtf → 一份可编辑 .docx，各自样式与图片保留）",
            "merged.docx",
            FileFormat("docx"),
            1,
            None,
            docx_ready,
            docx_reason,
            ("docx", "doc", "rtf", "odt"),
        ),
        OperationCapability(
            OperationType.MERGE_PRESENTATION,
            "PPT 真合并（多份 .pptx/.ppt → 一份可编辑 .pptx）",
            "merged.pptx",
            FileFormat("pptx"),
            1,
            None,
            pptx_ready,
            pptx_reason,
            ("pptx", "ppt"),
        ),
        OperationCapability(
            OperationType.IMAGE_COLLAGE,
            "多张图片合成一张（网格/纵向/横向，可设列数、间距、底色）",
            "collage.png",
            FileFormat("png"),
            2,
            None,
            pil_ready,
            image_reason,
            _IMAGE_FORMATS,
        ),
        OperationCapability(
            OperationType.PDF_OPTIMIZE,
            "压缩与优化（基础/强力/PDF-A/扫描增强）",
            "optimized.pdf",
            pdf,
            1,
            1,
            pymupdf_ready,
            pdf_reason,
            ("pdf",),
        ),
        OperationCapability(
            OperationType.PDF_PASSWORD,
            "加密 / 解除密码",
            "secured.pdf",
            pdf,
            1,
            1,
            pymupdf_ready,
            pdf_reason,
            ("pdf",),
        ),
        OperationCapability(
            OperationType.CONTENT_CLEANUP,
            "清除内容（去水印/删文本/自动脱敏）",
            "cleaned.pdf",
            pdf,
            1,
            1,
            pymupdf_ready,
            pdf_reason,
            ("pdf",),
        ),
        OperationCapability(
            OperationType.FILL_PDF_FORM,
            "填写 PDF 表单",
            "filled.pdf",
            pdf,
            1,
            1,
            pymupdf_ready,
            pdf_reason,
            ("pdf",),
        ),
        OperationCapability(
            OperationType.PDF_EDIT_TEXT,
            "编辑文字（查找替换，近似等长）",
            "edited.pdf",
            pdf,
            1,
            1,
            pymupdf_ready,
            pdf_reason,
            ("pdf",),
        ),
        OperationCapability(
            OperationType.PDF_EDIT_CONTENT,
            "块级编辑（改字/删字/换图/贴图/签名图/批注/批注扁平化/表单字段创建编辑）",
            "edited.pdf",
            pdf,
            1,
            2,
            pymupdf_ready,
            pdf_reason,
            ("pdf",),
            extra_accepted_formats=_IMAGE_FORMATS,
        ),
        OperationCapability(
            OperationType.PDF_ANNOTATIONS,
            "导出批注清单（JSON：页码/类型/坐标/内容）",
            "annotations.json",
            json_format,
            1,
            1,
            pymupdf_ready,
            pdf_reason,
            ("pdf",),
        ),
        OperationCapability(
            OperationType.PDF_COMPARE,
            "比较与评分（差异报告/质量评分）",
            "comparison.md",
            markdown,
            2,
            2,
            pymupdf_ready,
            pdf_reason,
            ("pdf",),
        ),
        OperationCapability(
            OperationType.PDF_OUTLINE,
            "生成大纲目录（标题层级 + 页码）",
            "outline.md",
            markdown,
            1,
            1,
            pymupdf_ready,
            pdf_reason,
            ("pdf",),
        ),
        OperationCapability(
            OperationType.EXTRACT_FIELDS,
            "字段抽取（发票/合同/简历 → JSON）",
            "extracted.json",
            json_format,
            1,
            1,
            pymupdf_ready,
            pdf_reason,
            ("pdf",),
        ),
        OperationCapability(
            OperationType.INVOICE_LEDGER,
            "批量发票台账（多份发票 → Excel）",
            "invoice_ledger.xlsx",
            spreadsheet,
            1,
            None,
            xlsx_ready,
            xlsx_reason,
            ("pdf",),
        ),
        OperationCapability(
            OperationType.CLASSIFY_ARCHIVE,
            "智能分类归档（发票/合同/简历）",
            "classified.zip",
            archive,
            1,
            None,
            pymupdf_ready,
            pdf_reason,
            ("pdf",),
        ),
    ]
    return capabilities


def _build_handlers(ghostscript: GhostscriptRunner) -> dict[OperationType, OperationHandler]:
    handlers: dict[OperationType, OperationHandler] = {
        OperationType.MANAGE_PAGES: manage_pages,
        OperationType.SPLIT_PDF: split_pdf,
        OperationType.ROTATE_PDF: rotate_pdf,
        OperationType.CROP_PDF: crop_pdf,
        OperationType.ADD_PAGE_NUMBERS: add_page_numbers,
        OperationType.ADD_WATERMARK: add_watermark,
        OperationType.IMAGES_TO_PDF: images_to_pdf,
        OperationType.MERGE_DOCUMENTS: merge_documents,
        OperationType.MERGE_DOCUMENTS_IMAGES: merge_documents_images,
        OperationType.IMAGE_COLLAGE: image_collage,
        OperationType.MERGE_WORD: merge_word_documents,
        OperationType.MERGE_PRESENTATION: merge_presentations,
        OperationType.PDF_OPTIMIZE: lambda sources, target, params: pdf_optimize(
            sources, target, params, ghostscript
        ),
        OperationType.PDF_PASSWORD: pdf_password,
        OperationType.CONTENT_CLEANUP: content_cleanup,
        OperationType.FILL_PDF_FORM: fill_pdf_form,
        OperationType.PDF_EDIT_TEXT: edit_pdf_text,
        OperationType.PDF_EDIT_CONTENT: edit_pdf_content,
        OperationType.PDF_ANNOTATIONS: export_annotations,
        OperationType.PDF_COMPARE: pdf_compare,
        OperationType.PDF_OUTLINE: generate_outline,
        OperationType.EXTRACT_FIELDS: extract_fields,
        OperationType.INVOICE_LEDGER: invoice_ledger,
        OperationType.CLASSIFY_ARCHIVE: classify_archive,
    }
    return handlers


def _build_probers(status: _ProbeStatus) -> dict[OperationType, Prober]:
    pymupdf = status.pymupdf
    pil = status.pil
    openpyxl_probe = status.openpyxl
    docx_probe = status.docx
    pptx_probe = status.pptx
    probers: dict[OperationType, Prober] = {
        OperationType.MANAGE_PAGES: pymupdf,
        OperationType.SPLIT_PDF: pymupdf,
        OperationType.ROTATE_PDF: pymupdf,
        OperationType.CROP_PDF: pymupdf,
        OperationType.ADD_PAGE_NUMBERS: pymupdf,
        OperationType.ADD_WATERMARK: pymupdf,
        OperationType.IMAGES_TO_PDF: pil,
        OperationType.MERGE_DOCUMENTS: pymupdf,
        OperationType.MERGE_DOCUMENTS_IMAGES: pymupdf,
        OperationType.IMAGE_COLLAGE: pil,
        OperationType.MERGE_WORD: docx_probe,
        OperationType.MERGE_PRESENTATION: pptx_probe,
        OperationType.PDF_OPTIMIZE: pymupdf,
        OperationType.PDF_PASSWORD: pymupdf,
        OperationType.CONTENT_CLEANUP: pymupdf,
        OperationType.FILL_PDF_FORM: pymupdf,
        OperationType.PDF_EDIT_TEXT: pymupdf,
        OperationType.PDF_EDIT_CONTENT: pymupdf,
        OperationType.PDF_ANNOTATIONS: pymupdf,
        OperationType.PDF_COMPARE: pymupdf,
        OperationType.PDF_OUTLINE: pymupdf,
        OperationType.EXTRACT_FIELDS: pymupdf,
        OperationType.INVOICE_LEDGER: openpyxl_probe,
        OperationType.CLASSIFY_ARCHIVE: pymupdf,
    }
    return probers


def build_operation_registry(storage=None) -> OperationRegistry:
    status = _load_probes()
    ghostscript = GhostscriptRunner()
    capabilities = _build_capabilities(status)
    handlers = _build_handlers(ghostscript)
    probers = _build_probers(status)
    categorised = [
        replace(item, category=_OPERATION_CATEGORIES.get(item.operation, "其他"))
        for item in capabilities
    ]
    logger.debug("operation_registry_built operations=%d", len(categorised))
    return OperationRegistry(categorised, handlers, storage, probers)
