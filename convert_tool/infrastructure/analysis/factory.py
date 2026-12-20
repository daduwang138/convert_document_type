"""公式识别链的装配工厂：按配置组合启发式 / Windows OCR / HTTP 模型 / pix2tex 后端。"""

from __future__ import annotations

from convert_tool.domain.ports import FormulaRecognizer

from ..ocr.windows_engine import WindowsMediaOcrEngine
from .recognizers import (
    FormulaRecognitionChain,
    HeuristicFormulaRecognizer,
    HttpFormulaRecognizer,
    InProcessPix2TexRecognizer,
    WindowsOcrFormulaRecognizer,
)


def build_formula_chain(
    storage=None,
    render_zoom: float | None = None,
    endpoint: str | None = None,
    api_key: str | None = None,
    timeout: float = 10.0,
    allow_private: bool = False,
) -> FormulaRecognitionChain:
    """按可用性装配公式识别链；配置了 endpoint 时加入外部模型后端。"""
    backends: list[FormulaRecognizer] = [
        HeuristicFormulaRecognizer(),
        WindowsOcrFormulaRecognizer(WindowsMediaOcrEngine(storage, render_zoom)),
    ]
    if endpoint:
        backends.append(HttpFormulaRecognizer(endpoint, api_key, timeout, allow_private))
    backends.append(InProcessPix2TexRecognizer())
    return FormulaRecognitionChain(backends)
