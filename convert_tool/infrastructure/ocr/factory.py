from __future__ import annotations

import importlib
import shutil
import subprocess

from convert_tool.domain.ports import OcrEngine

from .engines import (
    OCR_RENDER_ZOOM,
    RapidOcrEngine,
    TesseractOcrEngine,
    UnavailableOcrEngine,
)

UNAVAILABLE_REASON = (
    "未检测到可用 OCR 引擎：当前 Python 3.15 缺少 onnxruntime / paddlepaddle 的兼容 wheel，"
    "本机也未安装 Tesseract。启用方式：① 使用 Python 3.11–3.12 后 "
    "pip install rapidocr-onnxruntime；② 安装 Tesseract 并加入 PATH（中文需 chi_sim 语言包）。"
)


def _tesseract_languages(executable: str) -> tuple[str, ...]:
    try:
        completed = subprocess.run(
            [executable, "--list-langs"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ()
    installed = {line.strip() for line in completed.stdout.splitlines()}
    return tuple(lang for lang in ("chi_sim", "eng") if lang in installed)


def build_ocr_engine(
    languages: tuple[str, ...] = (),
    storage=None,
    render_zoom: float = OCR_RENDER_ZOOM,
) -> OcrEngine:
    try:
        importlib.import_module("rapidocr_onnxruntime")
    except Exception:
        pass
    else:
        return RapidOcrEngine(storage, languages, render_zoom)

    executable = shutil.which("tesseract")
    if executable:
        selected = languages or _tesseract_languages(executable)
        return TesseractOcrEngine(executable, selected, storage, render_zoom)
    return UnavailableOcrEngine(UNAVAILABLE_REASON)
