"""引擎选择：由页面画像决定用哪条转换路线。

* 全表单页 → 坐标重建引擎（票据几乎无损）；
* 其余 → pdf2docx 引擎（正文型 / 混合型）。

选择结果只决定「DOCX 怎么生成」，不决定后续保真处理——两引擎统一走同一条链。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from .ir import DocumentIR, PageKind


class EngineKind(str, Enum):
    COORDINATE = "coordinate"
    PDF2DOCX = "pdf2docx"


@dataclass(frozen=True)
class EngineChoice:
    engine: EngineKind
    reason: str


def choose_engine(ir: DocumentIR) -> EngineChoice:
    """按画像选引擎；混合文档优先保住正文内容，交给通用引擎。"""
    if not ir.pages:
        return EngineChoice(EngineKind.PDF2DOCX, "空文档")
    if ir.all_form:
        return EngineChoice(
            EngineKind.COORDINATE,
            f"{len(ir.pages)} 页均为表单型",
        )
    counts = {kind: sum(1 for page in ir.pages if page.kind is kind) for kind in PageKind}
    detail = "、".join(f"{kind.value}={count}" for kind, count in counts.items() if count)
    return EngineChoice(
        EngineKind.PDF2DOCX,
        f"非全表单页（{detail}）",
    )
