from __future__ import annotations

import importlib

from convert_tool.domain.ports import OcrEngine

from .engines import RapidOcrEngine, UnavailableOcrEngine

UNAVAILABLE_REASON = (
    "未检测到可用 OCR 引擎：当前 Python 3.15 缺少 onnxruntime / paddlepaddle 的兼容 wheel，"
    "本机也未安装 Tesseract。可选方案：使用 Python 3.11–3.12 后执行 "
    "pip install rapidocr-onnxruntime，或安装 Tesseract 并接入对应适配器。"
)


def build_ocr_engine() -> OcrEngine:
    try:
        importlib.import_module("rapidocr_onnxruntime")
    except Exception:
        return UnavailableOcrEngine(UNAVAILABLE_REASON)
    return RapidOcrEngine()
