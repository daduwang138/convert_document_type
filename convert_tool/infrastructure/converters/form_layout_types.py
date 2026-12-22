"""票据坐标重建的共享常量与数据结构。

geometry / docx 两个模块都依赖这里，避免互相导入形成环。
"""

from __future__ import annotations

from dataclasses import dataclass, field

# 1 磅 = 20 twip；1 磅 = 12700 EMU
TWIPS_PER_PT = 20
EMU_PER_PT = 12700
_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_WP = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"

# 票据关键词：命中才考虑走坐标重建，避免把普通论文/报告误判成表单。
_INVOICE_HINTS = (
    "发票",
    "票据",
    "增值税",
    "行程单",
    "火车票",
    "航空运输电子客票",
    "完税证明",
)
# 单次最多重建的页数；再多说明不是「一叠票据」而是长文档。
_MAX_FORM_PAGES = 12
# 长横线 / 长竖线的判定比例：构成表格外框的线必须够长。
_LONG_RULE_WIDTH_RATIO = 0.45
_LONG_RULE_HEIGHT_RATIO = 0.20
# 表格区域至少要占页面这个比例，否则不认为是表单。
_MIN_REGION_AREA_RATIO = 0.15
# 文字行聚类的 y 重叠比例。
_ROW_OVERLAP_RATIO = 0.4
# 同一行内两个文本块间距超过该值（磅）时用制表位对齐，否则直接拼接。
_TAB_GAP_PT = 8.0
# 图片渲染倍率：288 DPI，足够打印，体积可控。
_RENDER_ZOOM = 4.0
# 页边距（磅）：与参考件一致，正文左边界 12.4，上边界 20。
_MARGIN_LEFT = 12.4
_MARGIN_TOP = 20.0
# 页眉三栏宽度：标题 / 标签 / 数值。
_HEADER_COLUMNS = (420.9, 48.1, 112.9)


@dataclass(frozen=True)
class TextRun:
    """一个 PDF 文本片段（同一字体/字号/颜色）。"""

    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    size: float
    color: int
    font: str
    bold: bool
    vertical: bool

    @property
    def center_x(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def center_y(self) -> float:
        return (self.y0 + self.y1) / 2


@dataclass(frozen=True)
class Rule:
    """一条水平或垂直框线；style 为 OOXML 边框样式（single/dotted/dashed）。"""

    horizontal: bool
    pos: float
    start: float
    end: float
    color: tuple[float, float, float]
    width: float
    style: str = "single"

    @property
    def length(self) -> float:
        return self.end - self.start


@dataclass
class Cell:
    """表格里的一个单元格（已合并后的逻辑单元）。"""

    x0: float
    x1: float
    y0: float
    y1: float
    runs: list[TextRun] = field(default_factory=list)
    vertical: bool = False


@dataclass
class Row:
    y0: float
    y1: float
    cells: list[Cell] = field(default_factory=list)


@dataclass
class Rect:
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

    @property
    def area(self) -> float:
        return self.width * self.height


@dataclass
class PageLayout:
    rows: list[Row]
    region: Rect
    outside: list[TextRun]
    images: list[tuple[Rect, bool]]  # (位置, 是否置于文字下层)
    horizontal: list[Rule]
    vertical: list[Rule]
