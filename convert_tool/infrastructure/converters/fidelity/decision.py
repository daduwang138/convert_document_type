"""PDF → DOCX 的执行计划：把「走哪条路线」收敛成一个纯函数。

为什么单独成模块：这些判据过去散在 `PdfToDocxConverter.convert` 里（扫描件、显式
保留原版式、票据坐标重建、图册密集直落、超长直落、单页多栏直落），每来一个失败
样本就往同一个方法里加一个分支——阈值散落、无法枚举、无法单测。这里把它们收敛成
`decide(facts, ir)`：输入只有文档级事实与页面画像，输出一个可断言的计划，不做任何
IO；`convert` 只负责按计划执行。

分工：事实采集（IO）在 `pdf.py`，决策（纯函数）在这里，执行（IO）仍在 `pdf.py`。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from math import ceil

from .engine import EngineChoice, EngineKind, choose_engine
from .ir import DocumentIR


class Route(str, Enum):
    """PDF → DOCX 的执行路线。"""

    #: 无文本层：交给扫描件回退（OCR）。
    SCANNED = "scanned"
    #: 用户显式选择「保留原版式」：直接坐标落版，页数严格对齐后返回。
    FIXED = "fixed"
    #: 票据/表单：按坐标重建表格，失败回退通用引擎。
    COORDINATE = "coordinate"
    #: 自动模式保守直落：页数守护式固定落版（含整页原图兜底），失败回退通用引擎。
    FIXED_GUARD = "fixed_guard"
    #: 自动模式单页多栏：直接坐标落版后仍走保真链。
    FIXED_LAYOUT = "fixed_layout"
    #: 通用引擎：pdf2docx 流式重排 + 保真链。
    PDF2DOCX = "pdf2docx"


@dataclass(frozen=True)
class DocxFacts:
    """决策所需的文档级事实；由 `pdf.py` 采集，采集本身可能读文件。"""

    source_pages: int
    scanned: bool = False
    #: 任务显式要求保留原版式（含全局开关生效的情形）。
    fixed_requested: bool = False
    #: 任务未指定版面模式：允许保守直落固定版式。
    auto_mode: bool = True
    file_size_mb: float = 0.0
    #: 单页且文本密度高（统计公报/指标解释这类整版信息图）。
    dense_single_page: bool = False
    multi_column: bool = False


@dataclass(frozen=True)
class DocxPlan:
    """决策结果：走哪条路线、为什么、失败时退到哪条。"""

    route: Route
    reason: str
    fallback: Route | None = None


@dataclass(frozen=True)
class DocxThresholds:
    """保守直落的阈值；集中在这里，便于评审与覆盖。"""

    #: 图册/矢量密集长文档：页数、体积与含图页占比同时满足才直落。
    dense_figure_min_pages: int = 20
    dense_figure_min_mb: float = 20.0
    dense_figure_image_ratio: float = 0.25
    dense_figure_min_image_pages: int = 2
    #: 超长文档：流式重排几乎必然页数漂移，先分块再回退代价太高。
    extreme_long_pages: int = 800


DEFAULT_THRESHOLDS = DocxThresholds()


def _dense_figure_reason(facts: DocxFacts, ir: DocumentIR | None, limits: DocxThresholds) -> str:
    if facts.source_pages < limits.dense_figure_min_pages:
        return ""
    if facts.file_size_mb < limits.dense_figure_min_mb:
        return ""
    pages = tuple(getattr(ir, "pages", ()) or ())
    if not pages:
        return ""
    image_pages = sum(1 for page in pages if getattr(page, "image_count", 0) > 0)
    required = max(
        limits.dense_figure_min_image_pages, ceil(len(pages) * limits.dense_figure_image_ratio)
    )
    if image_pages < required:
        return ""
    return f"图册/矢量密集长文档（{facts.source_pages} 页 / {facts.file_size_mb:.0f} MB / 含图页 {image_pages}）"


def _auto_fixed_reason(facts: DocxFacts, ir: DocumentIR | None, limits: DocxThresholds) -> str:
    """自动模式下是否跳过流式试错、直接保守落版；返回空串表示不拦截。"""
    dense = _dense_figure_reason(facts, ir, limits)
    if dense:
        return f"{dense}：流式重排必然页数膨胀"
    if facts.source_pages >= limits.extreme_long_pages:
        return f"超长文档（{facts.source_pages} 页 ≥ {limits.extreme_long_pages}）：流式重排页数漂移风险高"
    return ""


def decide(
    facts: DocxFacts,
    ir: DocumentIR | None = None,
    thresholds: DocxThresholds = DEFAULT_THRESHOLDS,
) -> DocxPlan:
    """纯函数：按事实与画像给出执行计划，不读文件、不写文件。"""
    if facts.scanned:
        return DocxPlan(Route.SCANNED, "无文本层，按扫描件走 OCR 回退")
    if facts.fixed_requested:
        return DocxPlan(Route.FIXED, "用户显式选择保留原版式")

    choice: EngineChoice = (
        choose_engine(ir) if ir is not None else EngineChoice(EngineKind.PDF2DOCX, "未提供画像")
    )
    if choice.engine is EngineKind.COORDINATE:
        return DocxPlan(Route.COORDINATE, choice.reason, fallback=Route.PDF2DOCX)

    if facts.auto_mode:
        reason = _auto_fixed_reason(facts, ir, thresholds)
        if reason:
            return DocxPlan(Route.FIXED_GUARD, reason, fallback=Route.PDF2DOCX)

    if facts.source_pages == 1 and facts.dense_single_page and facts.multi_column:
        return DocxPlan(Route.FIXED_LAYOUT, "单页高密度多栏：流式会混排栏序并膨胀页数")

    return DocxPlan(Route.PDF2DOCX, choice.reason)
