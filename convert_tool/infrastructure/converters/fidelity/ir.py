"""中间表示（IR）：两引擎共用的页面画像与元素清单。

IR 只描述「源 PDF 是什么」，不描述「DOCX 怎么写」——保真 pass 拿到 IR 后
自己去读 DOCX 节点做修补。这样坐标重建引擎和 pdf2docx 引擎输出同一种 IR，
后处理不再分成两套逻辑。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path


class PageKind(str, Enum):
    """页面画像：表单型 / 正文型 / 混合型。"""

    FORM = "form"
    BODY = "body"
    MIXED = "mixed"


@dataclass(frozen=True)
class PageIR:
    """一页的画像与几何证据。"""

    index: int
    width: float
    height: float
    kind: PageKind
    form_score: float
    line_count: int
    rule_count: int
    image_count: int
    table_area_ratio: float
    column_count: int
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class DocumentIR:
    """整份 PDF 的画像。"""

    source: Path
    pages: tuple[PageIR, ...]
    sampled: bool = False

    @property
    def kinds(self) -> frozenset[PageKind]:
        return frozenset(page.kind for page in self.pages)

    @property
    def all_form(self) -> bool:
        return bool(self.pages) and self.kinds == frozenset({PageKind.FORM})

    @property
    def any_form(self) -> bool:
        return any(page.kind is PageKind.FORM for page in self.pages)
