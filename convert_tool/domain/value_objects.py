from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum

from .exceptions import UnsupportedFormatError

_ALIASES: Mapping[str, str] = {
    "jpeg": "jpg",
    "jpe": "jpg",
    "jpeg2000": "jp2",
    "j2k": "jp2",
    "heif": "heic",
    "tif": "tiff",
    "htm": "html",
    "text": "txt",
    "markdown": "md",
    "tex": "latex",
    "ltx": "latex",
}

# 落盘后缀与内部标识不一致的目标格式（其余格式直接用 .<标识>）
_EXTENSIONS: Mapping[str, str] = {"latex": ".tex"}


@dataclass(frozen=True)
class FileFormat:
    value: str

    def __post_init__(self) -> None:
        normalized = self.value.strip().lower().lstrip(".")
        normalized = _ALIASES.get(normalized, normalized)
        if not normalized or not normalized.replace("-", "").isalnum():
            raise UnsupportedFormatError(f"无法识别的文件格式: {self.value!r}")
        object.__setattr__(self, "value", normalized)

    @classmethod
    def from_filename(cls, filename: str) -> FileFormat:
        name = filename.replace("\\", "/").rsplit("/", 1)[-1]
        if "." not in name or name.endswith("."):
            raise UnsupportedFormatError(f"文件缺少扩展名: {filename!r}")
        return cls(name.rsplit(".", 1)[-1])

    @property
    def extension(self) -> str:
        # 少数目标的落盘后缀与内部标识不同（LaTeX 源文件惯例是 .tex）
        return _EXTENSIONS.get(self.value, f".{self.value}")

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class ConversionKey:
    source: FileFormat
    target: FileFormat

    def __str__(self) -> str:
        return f"{self.source} -> {self.target}"


class LayoutMode(str, Enum):
    """PDF → Word 的落版方式。

    FLOW：文本流重排（pdf2docx），好编辑，但分页会相对源文件漂移；
    FIXED：保留原始版式，按页面坐标落版，页数与源文件一致，代价是文本框不参与重排。
    """

    FLOW = "flow"
    FIXED = "fixed"

    @classmethod
    def parse(cls, value: object) -> LayoutMode | None:
        """把外部输入（表单字符串/枚举）转成模式；空值表示沿用全局默认。"""
        if value is None:
            return None
        if isinstance(value, cls):
            return value
        text = str(value).strip().lower()
        if not text:
            return None
        for member in cls:
            if member.value == text:
                return member
        raise ValueError(f"不支持的版面模式: {value!r}")


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    EXPIRED = "expired"

    @classmethod
    def terminal(cls) -> frozenset[TaskStatus]:
        """终态集合，所有状态守卫与清理判定统一由此处派生。"""
        return frozenset({cls.COMPLETED, cls.FAILED, cls.EXPIRED})


class Quality(str, Enum):
    LOSSLESS = "lossless"
    HIGH = "high"
    BEST_EFFORT = "best_effort"


@dataclass(frozen=True)
class Document:
    file_id: str
    name: str
    format: FileFormat
    size: int


@dataclass(frozen=True)
class Capability:
    key: ConversionKey
    quality: Quality
    label: str
    available: bool
    reason: str = ""
    # 非阻断提示：当外部工具（WPS / Office）保真更好时告知用户，不拦阻本工具转换。
    hint: str = ""


class OperationType(str, Enum):
    """面向用户的文档操作：同类操作合并为复合入口，由 action/mode 参数分流。"""

    # 页面与版面
    MANAGE_PAGES = "manage_pages"
    SPLIT_PDF = "split_pdf"
    ROTATE_PDF = "rotate_pdf"
    CROP_PDF = "crop_pdf"
    ADD_PAGE_NUMBERS = "add_page_numbers"
    ADD_WATERMARK = "add_watermark"
    IMAGES_TO_PDF = "images_to_pdf"
    # 任意来源（Word / PPT / Excel / 图片 / PDF）按顺序合成一份 PDF
    MERGE_DOCUMENTS = "merge_documents"
    # 同上，但落盘为图片：每页一张 PNG/JPG，打包成 ZIP
    MERGE_DOCUMENTS_IMAGES = "merge_documents_images"
    # 纯 Word 真合并（OPC 级拼装，保留各自样式/图片），输出 .docx
    MERGE_WORD = "merge_word"
    # 纯 PPT 真合并（PowerPoint Slides.InsertFromFile），输出 .pptx
    MERGE_PRESENTATION = "merge_presentation"
    # 多张图片拼成一张（网格/纵向/横向），不做滤镜
    IMAGE_COLLAGE = "image_collage"

    # 压缩与归档（含扫描件增强）
    PDF_OPTIMIZE = "pdf_optimize"

    # 安全与表单
    PDF_PASSWORD = "pdf_password"
    CONTENT_CLEANUP = "content_cleanup"
    FILL_PDF_FORM = "fill_pdf_form"

    # 内容编辑
    PDF_EDIT_TEXT = "pdf_edit_text"
    PDF_EDIT_CONTENT = "pdf_edit_content"

    # 比较与分析
    PDF_COMPARE = "pdf_compare"
    PDF_OUTLINE = "pdf_outline"

    # 数据抽取
    EXTRACT_FIELDS = "extract_fields"
    INVOICE_LEDGER = "invoice_ledger"
    CLASSIFY_ARCHIVE = "classify_archive"


@dataclass(frozen=True)
class OperationCapability:
    operation: OperationType
    label: str
    result_name: str
    result_format: FileFormat
    min_files: int
    max_files: int | None
    available: bool
    reason: str = ""
    accepted_formats: tuple[str, ...] = ()
    quality: Quality = Quality.HIGH
    # 界面分组用；由注册表赋值，前端据此渲染 optgroup。
    category: str = "其他"


class StageStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass(frozen=True)
class StageProgress:
    name: str
    label: str
    status: StageStatus = StageStatus.PENDING
    progress: int = 0
    message: str = ""


@dataclass(frozen=True)
class TextBlock:
    page: int
    text: str
    bbox: tuple[float, float, float, float]
    kind: str = "text"


class RegionKind(str, Enum):
    TEXT = "text"
    TABLE = "table"
    FORMULA = "formula"
    IMAGE = "image"
    HEADER_FOOTER = "header_footer"


@dataclass(frozen=True)
class LayoutRegion:
    kind: RegionKind
    page: int
    bbox: tuple[float, float, float, float]
    confidence: float = 1.0
    note: str = ""


class CoordinateSpace(str, Enum):
    PDF_POINT = "pdf_point"
    IMAGE_PIXEL = "image_pixel"


@dataclass(frozen=True)
class OcrGeometry:
    render_zoom: float = 1.0
    space: CoordinateSpace = CoordinateSpace.PDF_POINT

    def to_pdf_point(
        self, bbox: tuple[float, float, float, float]
    ) -> tuple[float, float, float, float]:
        if self.space is CoordinateSpace.PDF_POINT:
            return bbox
        return (
            bbox[0] / self.render_zoom,
            bbox[1] / self.render_zoom,
            bbox[2] / self.render_zoom,
            bbox[3] / self.render_zoom,
        )


@dataclass(frozen=True)
class OcrLine:
    text: str
    bbox: tuple[float, float, float, float] | None = None
    confidence: float = 1.0


@dataclass(frozen=True)
class DocumentAnalysis:
    page_count: int
    text_pages: int
    scanned_pages: int
    blocks: tuple[TextBlock, ...] = ()
    regions: tuple[LayoutRegion, ...] = ()

    @property
    def needs_ocr(self) -> bool:
        return self.scanned_pages > 0


@dataclass(frozen=True)
class OcrPage:
    page: int
    lines: tuple[str, ...] = ()
    boxes: tuple[OcrLine, ...] = ()
    geometry: OcrGeometry = OcrGeometry()


@dataclass(frozen=True)
class OcrStatus:
    engine: str
    available: bool
    reason: str = ""


@dataclass(frozen=True)
class BlobRef:
    token: str


class InsightKind(str, Enum):
    TITLE = "title"
    SECTION = "section"
    PARAGRAPH = "paragraph"
    KEY_VALUE = "key_value"
    TABLE = "table"
    FORMULA = "formula"
    IMAGE = "image"


@dataclass(frozen=True)
class DocumentInsight:
    kind: InsightKind
    text: str
    page: int
    bbox: tuple[float, float, float, float] | None = None
    key: str | None = None
    value: str | None = None
    note: str = ""


@dataclass(frozen=True)
class DocumentUnderstanding:
    page_count: int
    provider: str
    summary: str
    insights: tuple[DocumentInsight, ...] = ()
    warnings: tuple[str, ...] = ()
