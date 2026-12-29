"""统一的保真链：按元素类型组织修复 pass，两条引擎共用。

每个 pass 声明自己适用的引擎与页面画像；不适用的 pass 直接跳过并记录原因。
这样「字体只在票据路径生效」这类能力缺口不再可能悄悄出现——新 pass 必须显式
说明适用范围，链本身对两条引擎是对称的。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from .engine import EngineKind
from .ir import DocumentIR, PageKind

if TYPE_CHECKING:  # pragma: no cover - 仅类型检查
    from ..docx_session import DocxTarget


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
    apply: Callable[[FidelityContext, DocxTarget | None], int]

    def run(self, context: FidelityContext, document: DocxTarget | None = None) -> FidelityResult:
        if context.engine not in self.engines:
            return FidelityResult(self.name, skipped=f"引擎 {context.engine.value} 不适用")
        applicable = context.ir.kinds & self.pages
        if not applicable:
            return FidelityResult(self.name, skipped="无匹配页面画像")
        try:
            changed = self.apply(context, document)
        except Exception:  # 单个 pass 失败不应毁掉整份产物
            return FidelityResult(self.name, skipped="pass 执行失败")
        return FidelityResult(self.name, changed=changed)


_ALL_PAGES = frozenset(PageKind)
_BODY_ENGINE = frozenset({EngineKind.PDF2DOCX})
_BOTH_ENGINES = frozenset(EngineKind)


def _target(context: FidelityContext, document: DocxTarget | None) -> DocxTarget:
    """共享会话下用已打开的 Document，独立调用时退回路径。"""
    return context.docx_path if document is None else document


def _toc(context: FidelityContext, document: DocxTarget | None = None) -> int:
    from ..docx_toc import normalize_toc

    return normalize_toc(_target(context, document))


def _layout(context: FidelityContext, document: DocxTarget | None = None) -> int:
    from ..docx_layout import normalize_layout

    return normalize_layout(_target(context, document))


def _reading_order(context: FidelityContext, document: DocxTarget | None = None) -> int:
    from ..docx_layout_fidelity import restore_reading_order

    return restore_reading_order(_target(context, document), context.source_pdf)


def _image_position(context: FidelityContext, document: DocxTarget | None = None) -> int:
    from ..docx_layout_fidelity import restore_image_position

    return restore_image_position(_target(context, document), context.source_pdf)


def _formulas(context: FidelityContext, document: DocxTarget | None = None) -> int:
    from ..docx_layout_fidelity import restore_formulas

    return restore_formulas(_target(context, document))


def _formulas_ocr(context: FidelityContext, document: DocxTarget | None = None) -> int:
    from ..docx_layout_fidelity import restore_formulas_ocr

    return restore_formulas_ocr(_target(context, document), context.source_pdf)


def _merged_columns(context: FidelityContext, document: DocxTarget | None = None) -> int:
    from ..docx_layout_fidelity import restore_merged_columns

    return restore_merged_columns(_target(context, document))


def _degenerate_tables(context: FidelityContext, document: DocxTarget | None = None) -> int:
    from ..docx_layout_fidelity import restore_degenerate_tables

    return restore_degenerate_tables(_target(context, document), context.source_pdf)


def _table_rules(context: FidelityContext, document: DocxTarget | None = None) -> int:
    from .table_rules import restore_table_rules

    return restore_table_rules(_target(context, document), context.source_pdf)


def _table_header(context: FidelityContext, document: DocxTarget | None = None) -> int:
    from ..docx_layout_fidelity import restore_repeated_table_headers

    return restore_repeated_table_headers(_target(context, document))


def _title(context: FidelityContext, document: DocxTarget | None = None) -> int:
    from ..docx_layout_fidelity import restore_title_center

    return restore_title_center(_target(context, document))


def _font(context: FidelityContext, document: DocxTarget | None = None) -> int:
    from .font import apply_source_fonts

    return apply_source_fonts(_target(context, document), context.source_pdf)


def _spaces(context: FidelityContext, document: DocxTarget | None = None) -> int:
    from .spaces import restore_spaces

    return restore_spaces(_target(context, document), context.source_pdf)


def _text_rescue(context: FidelityContext, document: DocxTarget | None = None) -> int:
    from .text_rescue import rescue_missing_text

    return rescue_missing_text(_target(context, document), context.source_pdf)


def _flow_lines(context: FidelityContext, document: DocxTarget | None = None) -> int:
    from .flow_lines import restore_flow_lines

    return restore_flow_lines(_target(context, document), context.source_pdf)


def _page_header(context: FidelityContext, document: DocxTarget | None = None) -> int:
    from .page_header import promote_page_headers

    return promote_page_headers(_target(context, document), context.source_pdf)


def _vertical_text(context: FidelityContext, document: DocxTarget | None = None) -> int:
    from .vertical_text import restore_vertical_text

    return restore_vertical_text(_target(context, document), context.source_pdf)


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
        FidelityPass("table", _BODY_ENGINE, _ALL_PAGES, _merged_columns),
        FidelityPass(
            "borderless_table",
            _BODY_ENGINE,
            frozenset({PageKind.FORM, PageKind.MIXED}),
            _degenerate_tables,
        ),
        # 源框线校正：边框虚实/显隐与逻辑行以源 PDF 矢量线为准；排在退化表
        # 重建之后、表头标记之前，避免合并后的行影响表头结构判断。
        FidelityPass("table_rules", _BODY_ENGINE, _ALL_PAGES, _table_rules),
        # 表头重复是纯 DOCX 行属性修复：坐标/表单引擎生成的规则明细表同样需要，
        # 因此对两个引擎开放；pass 内部仍用高置信表头规则，表单键值不会被误标。
        FidelityPass("table_header", _BOTH_ENGINES, _ALL_PAGES, _table_header),
        FidelityPass("title", _BODY_ENGINE, _ALL_PAGES, _title),
        # 空格恢复：pdf2docx 丢弃独立空白 span 导致英文单词粘连；按源 PDF 文本流
        # 唯一匹配后只补缺失空格。放在 text_rescue / formula 之前，补回的段落不再处理。
        FidelityPass(
            "spaces",
            _BODY_ENGINE,
            frozenset({PageKind.BODY, PageKind.MIXED}),
            _spaces,
        ),
        # 文字兜底：pdf2docx 会把图注、公式标签、跨界段落判成图形丢字，最后一步按
        # 源页补回（保守口径，判不准就不动）。放在 font 之前，补回的段落一并拿字体。
        FidelityPass(
            "text_rescue",
            _BODY_ENGINE,
            frozenset({PageKind.BODY, PageKind.MIXED}),
            _text_rescue,
        ),
        # 公式转换必须在 text_rescue 之后：被 pdf2docx 判为 overlap 而丢失的公式行，
        # 会先由文字兜底补回普通段落，再在这里转成可编辑 OMML。
        FidelityPass("formula", _BODY_ENGINE, _ALL_PAGES, _formulas),
        # 公式 OCR 兜底：启发式没命中的文本层公式行（无数学符号但数学字体占主导），
        # 用 pix2tex 识别 PDF 行裁剪图再转 OMML；只在签名一致时替换，缺模型自动跳过。
        FidelityPass("formula_ocr", _BODY_ENGINE, _ALL_PAGES, _formulas_ocr),
        # 页眉页脚：每页重复画的同一行提到 Word 的页眉/页脚区，正文只留内容。
        # 必须放在 text_rescue 之后——兜底靠正文里的副本来判「此行已在产物中」。
        FidelityPass(
            "page_header",
            _BODY_ENGINE,
            frozenset({PageKind.BODY, PageKind.MIXED}),
            _page_header,
        ),
        # 竖排中文（表格里 90° 的表头）：pdf2docx 只排行，这类字逐字成行、整块丢失。
        # 补成 Word 竖排单元格（tbRlV），位置锚在它上方最近的一段正文之后。
        # 不限页型：标注为 form 的页也可能仍由正文引擎落版（如四/六级监考规程）。
        # 固定版式产物没有正文段落，pass 内部会自行跳过。
        FidelityPass("vertical_text", _BOTH_ENGINES, _ALL_PAGES, _vertical_text),
        # 字体 pass 对两引擎都生效：坐标引擎通常已自带正确字体，此处是空操作；
        # pdf2docx 引擎则借此补上此前缺失的字体/字号/颜色保真。
        FidelityPass("font", _BOTH_ENGINES, _ALL_PAGES, _font),
        # 源行锁定：把单栏纯文本段落的每个源 PDF 行用显式换行锁进 Word，
        # 并重算行距/段前距/缩进/字距；放在字体映射之后沿用已映射好的 rPr。
        FidelityPass(
            "flow_lines",
            _BODY_ENGINE,
            frozenset({PageKind.BODY, PageKind.MIXED}),
            _flow_lines,
        ),
    )


#: 需要加载识别模型的耗时步骤。流式稿的页数要等其余 pass 跑完才能定，自动模式下
#: 这一步推迟到确认流式稿会被保留之后再运行，避免白跑在注定被替换的稿子上。
DEFERRED_PASSES: tuple[str, ...] = ("formula_ocr",)


class FidelityChain:
    """顺序执行全部 pass，返回逐项结果供日志与测试检查。

    一次加载、一次落盘：十多个 pass 各自开/存同一份 DOCX 时，解包 + 重打包本身要占
    100 页 25 MB 产物的 7.3 秒二分之一以上、180 MB 的 911 页产物 40 秒以上。现在
    链先打开一份 Document 交给各 pass 原地改，全部跑完再统一保存。

    `DEFERRED_PASSES` 可以分两次运行：先 `run(include_deferred=False)`，之后再
    `run_deferred`；两次之间 DOCX 会落盘一次，供页数守护在中间核验。
    """

    def __init__(
        self,
        passes: Sequence[FidelityPass] | None = None,
        *,
        deferred: Sequence[str] = DEFERRED_PASSES,
    ) -> None:
        self._passes = tuple(passes) if passes is not None else _passes()
        self._deferred = frozenset(deferred)

    def run(
        self, context: FidelityContext, *, include_deferred: bool = True
    ) -> list[FidelityResult]:
        """按声明顺序执行 pass；`include_deferred=False` 时跳过耗时步骤。"""
        return self._run(context, lambda name: include_deferred or name not in self._deferred)

    def run_deferred(self, context: FidelityContext) -> list[FidelityResult]:
        """只执行被推迟的 pass，它们之间保持声明顺序。"""
        return self._run(context, self._deferred.__contains__)

    def _run(self, context: FidelityContext, keep: Callable[[str], bool]) -> list[FidelityResult]:
        from pathlib import Path

        from ..docx_session import commit_docx, load_docx

        document: DocxTarget | None = None
        owned = False
        if Path(context.docx_path).exists():
            document, owned = load_docx(context.docx_path)
        results = [pass_.run(context, document) for pass_ in self._passes if keep(pass_.name)]
        changed = any(result.changed for result in results)
        if owned and changed:
            commit_docx(document, context.docx_path, owned=owned)  # type: ignore[arg-type]
        return results
