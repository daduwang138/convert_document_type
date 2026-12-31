"""语义文档模型：描述一份文档「是什么」，供各目标格式的渲染器共用。

现有转换器直接从 PDF 生成目标文件，再修补产物，从不表达「这一段是标题、这一块是
表格」。本模型把解析与结构还原的结论固定下来：PDF 文本层和扫描件的识别结果先进入
这里，Word、Markdown、HTML 等渲染器只读取模型。模型只做记录，不涉及任何目标格式
的写法，也不做任何 IO；图片以引用表示，不保存字节。

每个块都带来源信息（页码、坐标、文字来自文本层还是识别、判定依据、置信度），
渲染器和验收层据此决定某个块能否重排、是否需要保守处理。
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, fields, is_dataclass
from enum import Enum
from types import NoneType, UnionType
from typing import Any, Union, get_args, get_origin, get_type_hints

__all__ = [
    "Align",
    "Box",
    "Caption",
    "Cell",
    "CharBox",
    "DocumentModel",
    "Evidence",
    "Figure",
    "Footnote",
    "Formula",
    "Line",
    "ListBlock",
    "Page",
    "PageKind",
    "Paragraph",
    "ParagraphRole",
    "Provenance",
    "Region",
    "RegionType",
    "Run",
    "Source",
    "Table",
    "model_from_dict",
    "model_to_dict",
]


class Source(str, Enum):
    """文字的来源。"""

    TEXT_LAYER = "text_layer"
    OCR = "ocr"


class Evidence(str, Enum):
    """类型与顺序的判定依据。"""

    EMBEDDED = "embedded"
    RULE = "rule"
    MODEL = "model"
    BOTH = "both"


class RegionType(str, Enum):
    """页面区域的类型。"""

    TITLE = "title"
    BODY = "body"
    TABLE = "table"
    FIGURE = "figure"
    CAPTION = "caption"
    HEADER = "header"
    FOOTER = "footer"
    FOOTNOTE = "footnote"
    FORMULA = "formula"
    LIST = "list"
    SEAL = "seal"
    HANDWRITING = "handwriting"
    UNDETERMINED = "undetermined"


class ParagraphRole(str, Enum):
    """段落在文档中的角色。"""

    BODY = "body"
    HEADING = "heading"
    LIST_ITEM = "list_item"
    CAPTION = "caption"
    FOOTNOTE = "footnote"
    HEADER = "header"
    FOOTER = "footer"
    TABLE_CELL = "table_cell"


class Align(str, Enum):
    ALIGN_LEFT = "left"
    ALIGN_CENTER = "center"
    ALIGN_RIGHT = "right"
    ALIGN_JUSTIFY = "justify"
    UNKNOWN = "unknown"


class PageKind(str, Enum):
    """页面画像，与 `converters/fidelity/ir.py` 的取值一致。"""

    FORM = "form"
    BODY = "body"
    MIXED = "mixed"


@dataclass(frozen=True)
class Box:
    """页面上的矩形，单位是 PDF 点，原点在左上角。"""

    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    def union(self, other: Box) -> Box:
        return Box(
            min(self.x0, other.x0),
            min(self.y0, other.y0),
            max(self.x1, other.x1),
            max(self.y1, other.y1),
        )


@dataclass(frozen=True)
class Provenance:
    """一个块或区域的来源。"""

    page: int
    box: Box
    source: Source
    evidence: Evidence
    confidence: float


@dataclass(frozen=True)
class CharBox:
    """一个字符及其位置和样式。"""

    text: str
    box: Box
    origin: tuple[float, float]
    source: Source
    font: str | None = None
    size: float | None = None
    color: int | None = None
    confidence: float | None = None
    #: 识别结果没有字号，按字符框高度估算时为 True。
    size_is_estimated: bool = False


@dataclass(frozen=True)
class Run:
    """样式相同的一段连续文字。"""

    text: str
    font: str | None = None
    size: float | None = None
    bold: bool = False
    italic: bool = False
    color: int | None = None


@dataclass(frozen=True)
class Line:
    """同一基线上的一串字符。"""

    chars: tuple[CharBox, ...]

    @property
    def text(self) -> str:
        return "".join(char.text for char in self.chars)

    @property
    def box(self) -> Box | None:
        if not self.chars:
            return None
        first = self.chars[0].box
        box = first
        for char in self.chars[1:]:
            box = box.union(char.box)
        return box


@dataclass(frozen=True)
class Paragraph:
    runs: tuple[Run, ...]
    provenance: Provenance
    role: ParagraphRole = ParagraphRole.BODY
    #: 标题层级，从 1 开始；非标题为 0。
    level: int = 0
    #: 列表项的层级，从 0 开始；非列表项为 0。
    list_level: int = 0
    align: Align = Align.UNKNOWN
    #: 首行缩进，单位是点。
    indent: float = 0.0
    #: 段前距离与行距，单位是点；未知时为 None。
    space_before: float | None = None
    line_spacing: float | None = None
    #: 锚定在本段的脚注（按正文引用 run 下标排序）；非锚点段落为空。
    footnotes: tuple[Footnote, ...] = ()

    @property
    def text(self) -> str:
        return "".join(run.text for run in self.runs)

    @property
    def is_empty(self) -> bool:
        return not self.text.strip()


@dataclass(frozen=True)
class ListBlock:
    items: tuple[Paragraph, ...]
    provenance: Provenance
    ordered: bool = False


@dataclass(frozen=True)
class Cell:
    text: str
    row: int
    col: int
    row_span: int = 1
    col_span: int = 1
    is_header: bool = False


@dataclass(frozen=True)
class Table:
    """单元格按合并后的网格记录；`rows` 与 `cols` 是网格的行列数。"""

    rows: int
    cols: int
    cells: tuple[Cell, ...]
    provenance: Provenance
    header_rows: int = 0
    caption: Paragraph | None = None
    #: 各列宽度与各行高度（PDF 点）；模型未记录几何时为空元组，由渲染器兜底估算。
    column_widths: tuple[float, ...] = ()
    row_heights: tuple[float, ...] = ()


@dataclass(frozen=True)
class Caption:
    text: str
    #: 图注或表题在对象的上方还是下方。
    above: bool = False


@dataclass(frozen=True)
class Figure:
    #: 图片的引用（存储句柄或文件路径），由渲染器自行解析。
    image_ref: str | None
    provenance: Provenance
    caption: Caption | None = None
    image_format: str | None = None


@dataclass(frozen=True)
class Formula:
    """公式：保留原文，另附 LaTeX 或 OMML 两种可编辑形式中的一种或两种。"""

    text: str
    provenance: Provenance
    display: bool = False
    latex: str | None = None
    omml: str | None = None
    label: str | None = None


@dataclass(frozen=True)
class Footnote:
    marker: str
    paragraph: Paragraph
    #: 锚点段落中承载上标标记的 run 下标；未知时为 -1。
    reference_run: int = -1


Block = Paragraph | ListBlock | Table | Figure | Formula


@dataclass(frozen=True)
class Region:
    """页面上一个带类型的区域；有文字内容的区域带一个块。

    P1-04 阶段以几何区域与字符行为主（`lines` 按区域内阅读顺序排列，`block`
    留给 P1-05 起合并生成）；`reasons` 记录几何/规则给出该类型的判定依据。
    """

    type: RegionType
    box: Box
    evidence: Evidence
    confidence: float
    block: Block | None = None
    reasons: tuple[str, ...] = ()
    lines: tuple[Line, ...] = ()


@dataclass(frozen=True)
class Page:
    index: int
    width: float
    height: float
    #: 按阅读顺序排列的区域。
    regions: tuple[Region, ...]
    kind: PageKind | None = None
    #: 版面正文区检测到的最大栏数（无正文或单栏为 1）。
    columns: int = 1


@dataclass(frozen=True)
class DocumentModel:
    """整份文档：若干页，每页若干区域。"""

    pages: tuple[Page, ...]
    source_name: str = ""

    def iter_blocks(self) -> Iterator[Block]:
        """按阅读顺序产出全部块。"""
        for page in self.pages:
            for region in page.regions:
                if region.block is not None:
                    yield region.block

    def to_dict(self) -> dict[str, Any]:
        return model_to_dict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> DocumentModel:
        return model_from_dict(payload)


def model_to_dict(model: DocumentModel) -> dict[str, Any]:
    """把模型转成可以直接写成 JSON 的字典。"""
    return _to_plain(model)


def model_from_dict(payload: dict[str, Any]) -> DocumentModel:
    """从 `model_to_dict` 的结果还原模型。"""
    return _from_plain(DocumentModel, payload)


def _to_plain(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value) and not isinstance(value, type):
        plain = {item.name: _to_plain(getattr(value, item.name)) for item in fields(value)}
        # 同一字段可能容纳多种块，还原时按类型名区分。
        plain["_type"] = type(value).__name__
        return plain
    if isinstance(value, tuple):
        return [_to_plain(item) for item in value]
    return value


def _from_plain(hint: Any, value: Any) -> Any:
    if value is None:
        return None
    origin = get_origin(hint)
    if origin in (Union, UnionType):
        return _from_union([arg for arg in get_args(hint) if arg is not NoneType], value)
    if isinstance(hint, type) and issubclass(hint, Enum):
        return hint(value)
    if origin is tuple:
        args = get_args(hint)
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(_from_plain(args[0], item) for item in value)
        return tuple(_from_plain(arg, item) for arg, item in zip(args, value, strict=True))
    if isinstance(hint, type) and is_dataclass(hint):
        hints = get_type_hints(hint)
        return hint(
            **{
                item.name: _from_plain(hints[item.name], value[item.name])
                for item in fields(hint)
                if item.name in value
            }
        )
    return value


def _from_union(candidates: list[Any], value: Any) -> Any:
    if len(candidates) == 1:
        return _from_plain(candidates[0], value)
    wanted = value.get("_type") if isinstance(value, dict) else None
    for candidate in candidates:
        if getattr(candidate, "__name__", None) == wanted:
            return _from_plain(candidate, value)
    raise TypeError(f"无法识别的块类型：{wanted!r}")
