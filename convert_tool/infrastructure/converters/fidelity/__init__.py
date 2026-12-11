"""PDF → DOCX 的统一保真架构。

三层：

1. `profiler`：逐页画像（表单型 / 正文型 / 混合型），取代文档级关键词硬判定；
2. `engine`：按画像选引擎（坐标重建 / pdf2docx），两者都写出 DOCX；
3. `chain`：一条元素级保真链，字体 / 表格 / 公式 / 图片等 pass 按适用范围执行。

对外只暴露 `profile_document`、`choose_engine`、`FidelityChain`、`FidelityContext`。
"""

from __future__ import annotations

from .chain import FidelityChain, FidelityContext, FidelityPass, FidelityResult
from .engine import EngineChoice, EngineKind, choose_engine
from .ir import DocumentIR, PageIR, PageKind
from .profiler import profile_document

__all__ = [
    "DocumentIR",
    "EngineChoice",
    "EngineKind",
    "FidelityChain",
    "FidelityContext",
    "FidelityPass",
    "FidelityResult",
    "PageIR",
    "PageKind",
    "profile_document",
    "choose_engine",
]
