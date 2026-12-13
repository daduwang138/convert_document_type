from __future__ import annotations

import importlib
import shutil
import subprocess
from importlib.util import find_spec
from pathlib import Path

from convert_tool.domain.ports import OcrEngine

from .engines import (
    RapidOcrEngine,
    TesseractOcrEngine,
    UnavailableOcrEngine,
)
from .runtime import RuntimeOcrEngine
from .windows_engine import INSTALL_HINT, WindowsMediaOcrEngine

UNAVAILABLE_REASON = (
    "未检测到可用 OCR 引擎。启用方式（任选其一）："
    "① Windows 10/11 推荐，纯 pip 且无需下载模型："
    f"{INSTALL_HINT}（需 cp312 兼容的 winrt-runtime）；"
    "② 安装系统级 Tesseract（Windows: winget install -e --id UB-Mannheim.TesseractOCR），"
    "把 tesseract.exe 加入 PATH，或用 CONVERT_TESSERACT_PATH 指定完整路径（中文需 chi_sim 语言包）；"
    "③ 在具备 onnxruntime wheel 的 Python 上 pip install rapidocr-onnxruntime。"
)


def pypi_tesseract_installed() -> bool:
    """PyPI 的 `tesseract` 是天文物理工具，与 OCR 引擎同名但无关。"""
    try:
        return find_spec("tesseract") is not None
    except (ImportError, ValueError, AttributeError):
        return False


def _unavailable_reason(configured: str | None = None) -> str:
    prefix = ""
    if configured:
        prefix = f"配置的 CONVERT_TESSERACT_PATH 无效（文件不存在）：{configured}。"
    if pypi_tesseract_installed():
        prefix += (
            "检测到 Python 包 `tesseract`（Tesselation based Recovery of Amorphous halo "
            "Concentrations，天文物理工具），它不是 OCR 引擎；`pip install Tesseract` 无效，"
            "可用 pip uninstall tesseract 移除。"
        )
    return prefix + UNAVAILABLE_REASON


def _resolve_tesseract(configured: str | None) -> str | None:
    if configured:
        path = Path(configured)
        return str(path) if path.is_file() else None
    return shutil.which("tesseract")


def tesseract_languages(executable: str) -> tuple[str, ...]:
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
    render_zoom: float | None = None,
    tesseract_path: str | None = None,
    workers: int | None = None,
) -> OcrEngine:
    try:
        importlib.import_module("rapidocr_onnxruntime")
    except Exception:
        pass
    else:
        return RapidOcrEngine(storage, languages, render_zoom, workers)

    executable = _resolve_tesseract(tesseract_path)
    if executable:
        selected = languages or tesseract_languages(executable)
        return TesseractOcrEngine(executable, selected, storage, render_zoom)
    windows = WindowsMediaOcrEngine(storage, render_zoom)
    if windows.status.available:
        return windows
    return UnavailableOcrEngine(_unavailable_reason(tesseract_path))


def build_runtime_ocr_engine(
    languages: tuple[str, ...] = (),
    storage=None,
    render_zoom: float | None = None,
    ttl_seconds: float = 30.0,
    tesseract_path: str | None = None,
    workers: int | None = None,
) -> OcrEngine:
    """组合根使用的入口：状态与执行都随环境变化，无需重启进程。"""
    return RuntimeOcrEngine(
        lambda: build_ocr_engine(languages, storage, render_zoom, tesseract_path, workers),
        ttl_seconds,
    )
