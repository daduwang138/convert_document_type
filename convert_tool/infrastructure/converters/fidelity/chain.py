"""统一的保真链：按元素类型组织修复 pass，两条引擎共用。

每个 pass 声明自己适用的引擎与页面画像；不适用的 pass 直接跳过并记录原因。
这样「字体只在票据路径生效」这类能力缺口不再可能悄悄出现——新 pass 必须显式
说明适用范围，链本身对两条引擎是对称的。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from .engine import EngineKind
from .ir import DocumentIR, PageKind


@dataclass(frozen=True)
class FidelityContext:
    """pass 的输入：产物 DOCX + 源 PDF 画像 + 使用的引擎。"""

    docx_path: Path
    source_pdf: Path
    ir: DocumentIR
    engine: EngineKind


@dataclass(frozen=True)
class FidelityResult:
    pass_name: str
    changed: int = 0
    skipped: str | None = None

    @property
    def ok(self) -> bool:
        return self.skipped is None


@dataclass(frozen=True)
class FidelityPass:
    """一个元素级修复 pass。"""

    name: str
    engines: frozenset[EngineKind]
    pages: frozenset[PageKind]
    apply: Callable[[FidelityContext], int]

    def run(self, context: FidelityContext) -> FidelityResult:
        if context.engine not in self.engines:
            return FidelityResult(self.name, skipped=f"引擎 {context.engine.value} 不适用")
        applicable = context.ir.kinds & self.pages
        if not applicable:
            return FidelityResult(self.name, skipped="无匹配页面画像")
        try:
            changed = self.apply(context)
        except Exception:  # 单个 pass 失败不应毁掉整份产物
            return FidelityResult(self.name, skipped="pass 执行失败")
        return FidelityResult(self.name, changed=changed)


_ALL_PAGES = frozenset(PageKind)
_BODY_ENGINE = frozenset({EngineKind.PDF2DOCX})
_BOTH_ENGINES = frozenset(EngineKind)


def _toc(context: FidelityContext) -> int:
    from ..docx_toc import normalize_toc

    return normalize_toc(context.docx_path)


def _layout(context: FidelityContext) -> int:
    from ..docx_layout import normalize_layout

    return normalize_layout(context.docx_path)


def _reading_order(context: FidelityContext) -> int:
    from ..docx_layout_fidelity import restore_reading_order

    return restore_reading_order(context.docx_path, context.source_pdf)


def _image_position(context: FidelityContext) -> int:
    from ..docx_layout_fidelity import restore_image_position

    return restore_image_position(context.docx_path, context.source_pdf)


def _formulas(context: FidelityContext) -> int:
    from ..docx_layout_fidelity import restore_formulas

    return restore_formulas(context.docx_path)


def _merged_columns(context: FidelityContext) -> int:
    from ..docx_layout_fidelity import restore_merged_columns

    return restore_merged_columns(context.docx_path)


def _degenerate_tables(context: FidelityContext) -> int:
    from ..docx_layout_fidelity import restore_degenerate_tables

    return restore_degenerate_tables(context.docx_path, context.source_pdf)


def _table_header(context: FidelityContext) -> int:
    from ..docx_layout_fidelity import restore_repeated_table_headers

    return restore_repeated_table_headers(context.docx_path)


def _title(context: FidelityContext) -> int:
    from ..docx_layout_fidelity import restore_title_center

    return restore_title_center(context.docx_path)


def _font(context: FidelityContext) -> int:
    from .font import apply_source_fonts

    return apply_source_fonts(context.docx_path, context.source_pdf)


def _passes() -> tuple[FidelityPass, ...]:
    """按执行顺序声明全部 pass。"""
    return (
        FidelityPass("toc", _BODY_ENGINE, _ALL_PAGES, _toc),
        FidelityPass("layout", _BODY_ENGINE, _ALL_PAGES, _layout),
        FidelityPass(
            "reading_order",
            _BODY_ENGINE,
            frozenset({PageKind.BODY, PageKind.MIXED}),
            _reading_order,
        ),
        FidelityPass("image", _BODY_ENGINE, _ALL_PAGES, _image_position),
        FidelityPass("formula", _BODY_ENGINE, _ALL_PAGES, _formulas),
        FidelityPass("table", _BODY_ENGINE, _ALL_PAGES, _merged_columns),
        FidelityPass(
            "borderless_table",
            _BODY_ENGINE,
            frozenset({PageKind.FORM, PageKind.MIXED}),
            _degenerate_tables,
        ),
        FidelityPass("table_header", _BODY_ENGINE, _ALL_PAGES, _table_header),
        FidelityPass("title", _BODY_ENGINE, _ALL_PAGES, _title),
        # 字体 pass 对两引擎都生效：坐标引擎通常已自带正确字体，此处是空操作；
        # pdf2docx 引擎则借此补上此前缺失的字体/字号/颜色保真。
        FidelityPass("font", _BOTH_ENGINES, _ALL_PAGES, _font),
    )


class FidelityChain:
    """顺序执行全部 pass，返回逐项结果供日志与测试检查。"""

    def __init__(self, passes: Sequence[FidelityPass] | None = None) -> None:
        self._passes = tuple(passes) if passes is not None else _passes()

    def run(self, context: FidelityContext) -> list[FidelityResult]:
        return [pass_.run(context) for pass_ in self._passes]
