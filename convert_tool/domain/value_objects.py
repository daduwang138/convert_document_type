from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum

from .exceptions import StorageError, UnsupportedFormatError

_ALIASES: Mapping[str, str] = {
    "jpeg": "jpg",
    "jpe": "jpg",
    # OOXML 宏/放映/模板容器与普通文档同构：读取由对应库按内容解析，
    # 转换产物仍输出无宏的标准 docx/xlsx/pptx，避免把宏当作新转换引擎。
    "docm": "docx",
    "dotx": "docx",
    "xlsm": "xlsx",
    "xltx": "xlsx",
    "pptm": "pptx",
    "ppsx": "pptx",
    "potx": "pptx",
    "jpeg2000": "jp2",
    "j2k": "jp2",
    "heif": "heic",
    # 相机 RAW 的各种厂商扩展名统一归入 raw，读取时仍按原文件后缀交给 rawpy/LibRaw。
    "3fr": "raw",
    "ari": "raw",
    "arw": "raw",
    "bay": "raw",
    "cr2": "raw",
    "cr3": "raw",
    "crw": "raw",
    "dcr": "raw",
    "dng": "raw",
    "erf": "raw",
    "fff": "raw",
    "iiq": "raw",
    "k25": "raw",
    "kdc": "raw",
    "mef": "raw",
    "mos": "raw",
    "mrw": "raw",
    "nef": "raw",
    "nrw": "raw",
    "orf": "raw",
    "ori": "raw",
    "pef": "raw",
    "raf": "raw",
    "rw2": "raw",
    "rwl": "raw",
    "rwz": "raw",
    "sr2": "raw",
    "srf": "raw",
    "srw": "raw",
    "x3f": "raw",
    "tif": "tiff",
    "htm": "html",
    "text": "txt",
    "markdown": "md",
    "yml": "yaml",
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


@dataclass(frozen=True)
class ImageExportOptions:
    """图片导出的像素格式与输出选项（普通模式 + 高级像素格式面板共用）。

    仅对「图片 → 图片」转换生效；未携带时沿用转换器默认值。
    """

    PRESETS = ("custom", "web", "ecommerce", "idphoto", "print", "scan", "screenshot")
    FLIPS = ("none", "horizontal", "vertical")
    COLOR_MODES = ("auto", "rgb", "rgba", "gray", "indexed", "bilevel")
    CHROMA = ("auto", "444", "422", "420")
    METADATA = ("strip", "safe", "keep")
    ROTATIONS = (0, 90, 180, 270)
    BIT_DEPTHS = ("auto", "8", "16")
    TIFF_COMPRESSIONS = ("none", "lzw", "zip", "g4")
    FRAMES = ("all", "first")
    ICC_MODES = ("keep", "strip", "srgb", "display_p3", "adobe_rgb")

    quality: int = 90
    target_size_kb: int | None = None
    width: int | None = None
    height: int | None = None
    dpi: float | None = None
    rotate: int = 0
    flip: str = "none"
    background: str = "keep"
    color_mode: str = "auto"
    chroma_subsampling: str = "auto"
    metadata: str = "strip"
    preset: str = "custom"
    bit_depth: str = "auto"
    palette_colors: int = 256
    dither: bool = True
    tiff_compression: str = "lzw"
    frames: str = "all"
    ico_multi_size: bool = False
    icc: str = "keep"

    def __post_init__(self) -> None:
        if not 1 <= self.quality <= 100:
            raise ValueError("图片质量必须在 1–100 之间")
        if self.target_size_kb is not None and not 1 <= self.target_size_kb <= 102400:
            raise ValueError("目标体积必须在 1–102400 KB 之间")
        for label, value in (("宽度", self.width), ("高度", self.height)):
            if value is not None and not 1 <= value <= 20000:
                raise ValueError(f"{label}必须在 1–20000 像素之间")
        if self.dpi is not None and not 1 <= self.dpi <= 2400:
            raise ValueError("DPI 必须在 1–2400 之间")
        self._require_choice("旋转角度", self.rotate, self.ROTATIONS)
        self._require_choice("翻转方式", self.flip, self.FLIPS)
        if self.background not in ("keep", "white", "black") and not self._is_hex_color(
            self.background
        ):
            raise ValueError("背景色只能是 keep / white / black 或 #rrggbb")
        self._require_choice("颜色模式", self.color_mode, self.COLOR_MODES)
        self._require_choice("色度采样", self.chroma_subsampling, self.CHROMA)
        self._require_choice("元数据策略", self.metadata, self.METADATA)
        self._require_choice("位深", self.bit_depth, self.BIT_DEPTHS)
        if self.bit_depth == "16" and self.color_mode in ("bilevel", "indexed"):
            raise ValueError("二值/索引色不支持 16 位输出")
        if not 2 <= self.palette_colors <= 256:
            raise ValueError("调色板颜色数必须在 2–256 之间")
        if not isinstance(self.dither, bool):
            raise ValueError("抖动选项必须是布尔值")
        self._require_choice("TIFF 压缩", self.tiff_compression, self.TIFF_COMPRESSIONS)
        self._require_choice("多帧策略", self.frames, self.FRAMES)
        if not isinstance(self.ico_multi_size, bool):
            raise ValueError("ICO 多尺寸选项必须是布尔值")
        self._require_choice("ICC 策略", self.icc, self.ICC_MODES)
        if self.preset not in self.PRESETS and not (
            self.preset.isidentifier() and len(self.preset) <= 32
        ):
            raise ValueError("未知的图片导出预设")

    @staticmethod
    def _require_choice(label: str, value: object, allowed: tuple) -> None:
        if value not in allowed:
            options = " / ".join(str(item) for item in allowed)
            raise ValueError(f"{label}只能是 {options}")

    @staticmethod
    def _is_hex_color(value: str) -> bool:
        if len(value) != 7 or not value.startswith("#"):
            return False
        return all(char in "0123456789abcdefABCDEF" for char in value[1:])

    def to_dict(self) -> dict[str, object]:
        return {
            "quality": self.quality,
            "target_size_kb": self.target_size_kb,
            "width": self.width,
            "height": self.height,
            "dpi": self.dpi,
            "rotate": self.rotate,
            "flip": self.flip,
            "background": self.background,
            "color_mode": self.color_mode,
            "chroma_subsampling": self.chroma_subsampling,
            "metadata": self.metadata,
            "preset": self.preset,
            "bit_depth": self.bit_depth,
            "palette_colors": self.palette_colors,
            "dither": self.dither,
            "tiff_compression": self.tiff_compression,
            "frames": self.frames,
            "ico_multi_size": self.ico_multi_size,
            "icc": self.icc,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object] | None) -> ImageExportOptions | None:
        if not data:
            return None
        allowed = {
            "quality",
            "target_size_kb",
            "width",
            "height",
            "dpi",
            "rotate",
            "flip",
            "background",
            "color_mode",
            "chroma_subsampling",
            "metadata",
            "preset",
            "bit_depth",
            "palette_colors",
            "dither",
            "tiff_compression",
            "frames",
            "ico_multi_size",
            "icc",
        }
        values = {key: value for key, value in data.items() if key in allowed and value is not None}
        return cls(**values)  # type: ignore[arg-type]


ARTIFACT_KINDS = ("reflow", "mixed", "fixed", "raster")


@dataclass(frozen=True)
class ArtifactInfo:
    """PDF → Word 产物形态与结构摘要（由转换器上报，随任务持久化并返回给前端）。

    kind 取值：reflow（可编辑/无文本框）、mixed（部分定位）、fixed（保留原版式/文字在文本框内）、
    raster（整页图片）。textbox_ratio 为文本框内有文字段落占全部有文字段落的比例；
    page_count_match 为 None 表示未核验页数（例如显式可编辑模式不额外启动 Office 数页数）。
    """

    kind: str
    textbox_ratio: float | None = None
    table_count: int | None = None
    page_count_match: bool | None = None
    source_pages: int | None = None
    output_pages: int | None = None

    def __post_init__(self) -> None:
        if self.kind not in ARTIFACT_KINDS:
            raise ValueError(f"未知的产物形态: {self.kind!r}")
        if self.textbox_ratio is not None and not 0.0 <= self.textbox_ratio <= 1.0:
            raise ValueError(f"文本框占比必须在 0–1 之间: {self.textbox_ratio}")
        if self.table_count is not None and self.table_count < 0:
            raise ValueError(f"表格数量不能为负: {self.table_count}")

    def to_dict(self) -> dict[str, object]:
        return {
            "kind": self.kind,
            "textbox_ratio": self.textbox_ratio,
            "table_count": self.table_count,
            "page_count_match": self.page_count_match,
            "source_pages": self.source_pages,
            "output_pages": self.output_pages,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object] | None) -> ArtifactInfo | None:
        if not data or data.get("kind") not in ARTIFACT_KINDS:
            return None
        return cls(
            kind=str(data["kind"]),
            textbox_ratio=data.get("textbox_ratio"),  # type: ignore[arg-type]
            table_count=data.get("table_count"),  # type: ignore[arg-type]
            page_count_match=data.get("page_count_match"),  # type: ignore[arg-type]
            source_pages=data.get("source_pages"),  # type: ignore[arg-type]
            output_pages=data.get("output_pages"),  # type: ignore[arg-type]
        )


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    EXPIRED = "expired"

    @classmethod
    def terminal(cls) -> frozenset[TaskStatus]:
        """终态集合，所有状态守卫与清理判定统一由此处派生。"""
        return _TERMINAL_STATUSES


# 终态集合在类定义之后绑定：状态守卫在每次轮询与清理循环里都会调用，避免反复重建。
_TERMINAL_STATUSES = frozenset({TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.EXPIRED})


class TaskKind(str, Enum):
    """任务类型：决定续传时由哪个用例重新执行。"""

    CONVERSION = "conversion"
    OPERATION = "operation"
    OCR_PIPELINE = "ocr_pipeline"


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
    PDF_ANNOTATIONS = "pdf_annotations"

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
    # 第 2 个及以后文件的格式白名单；为空时沿用 accepted_formats。
    # 用于「主文件 + 图片素材」这类同一操作内不同输入槽位格式不同的场景。
    extra_accepted_formats: tuple[str, ...] = ()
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
    notices: tuple[str, ...] = ()


@dataclass(frozen=True)
class OcrStatus:
    engine: str
    available: bool
    reason: str = ""


@dataclass(frozen=True)
class BlobRef:
    token: str

    def __post_init__(self) -> None:
        # 存储实现会把 token 直接拼成文件名；即使当前只由服务端生成，
        # 也在值对象处封死路径分隔符与 . / ..，避免将来被外部输入带穿。
        if not self.token or self.token in {".", ".."} or "/" in self.token or "\\" in self.token:
            raise StorageError(f"非法的存储句柄: {self.token!r}")
