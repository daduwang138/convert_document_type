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


def tesseract_installed_languages(executable: str) -> tuple[str, ...]:
    """读取 Tesseract 实际已安装的语言包（兼容不同版本写到 stdout/stderr）。"""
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
    output = f"{completed.stdout or ''}\n{completed.stderr or ''}"
    installed: list[str] = []
    for raw in output.splitlines():
        line = raw.strip()
        if not line or line.lower().startswith("list of available"):
            continue
        if line.startswith("-") or any(char.isspace() for char in line):
            continue
        if line.endswith(".traineddata"):
            line = line[: -len(".traineddata")]
        if line and line not in installed:
            installed.append(line)
    return tuple(installed)


def _preferred_tesseract_languages(installed: tuple[str, ...]) -> tuple[str, ...]:
    preferred = tuple(lang for lang in ("chi_sim", "eng") if lang in installed)
    return preferred or installed[:1]


def tesseract_languages(executable: str) -> tuple[str, ...]:
    return _preferred_tesseract_languages(tesseract_installed_languages(executable))


def _select_tesseract_languages(
    installed: tuple[str, ...],
    requested: tuple[str, ...],
) -> tuple[tuple[str, ...], str]:
    """优先使用请求且已安装的语言；探测失败（无输出）时保持请求原样。"""
    if not installed:
        return requested, ""
    if not requested:
        return _preferred_tesseract_languages(installed), ""
    selected = tuple(lang for lang in requested if lang in installed)
    missing = tuple(lang for lang in requested if lang not in installed)
    if missing:
        fallback = selected or _preferred_tesseract_languages(installed)
        warning = (
            f"请求的语言包 {'+'.join(missing)} 未安装，已回退到 {'+'.join(fallback) or '默认'}"
        )
        return fallback, warning
    return selected, ""


def _rapid_engine(languages, storage, render_zoom, workers) -> OcrEngine | None:
    try:
        importlib.import_module("rapidocr_onnxruntime")
    except Exception:
        return None
    return RapidOcrEngine(storage, languages, render_zoom, workers)


def _tesseract_engine(languages, storage, render_zoom, tesseract_path) -> OcrEngine | None:
    executable = _resolve_tesseract(tesseract_path)
    if not executable:
        return None
    installed = tesseract_installed_languages(executable)
    selected, warning = _select_tesseract_languages(installed, languages)
    return TesseractOcrEngine(
        executable,
        selected,
        storage,
        render_zoom,
        available_languages=installed,
        language_note=warning,
    )


def _windows_engine(storage, render_zoom) -> OcrEngine | None:
    windows = WindowsMediaOcrEngine(storage, render_zoom)
    return windows if windows.status.available else None


def build_ocr_engine(
    languages: tuple[str, ...] = (),
    storage=None,
    render_zoom: float | None = None,
    tesseract_path: str | None = None,
    workers: int | None = None,
    backend: str | None = None,
) -> OcrEngine:
    preferred = (backend or "auto").strip().lower()
    if preferred not in ("rapid", "tesseract", "windows"):
        preferred = "auto"
    if preferred == "windows":
        order = ("windows", "rapid", "tesseract")
    elif preferred == "tesseract":
        order = ("tesseract", "rapid", "windows")
    elif preferred == "rapid":
        order = ("rapid", "tesseract", "windows")
    else:
        order = ("rapid", "tesseract", "windows")
    for name in order:
        engine: OcrEngine | None
        if name == "rapid":
            engine = _rapid_engine(languages, storage, render_zoom, workers)
        elif name == "tesseract":
            engine = _tesseract_engine(languages, storage, render_zoom, tesseract_path)
        else:
            engine = _windows_engine(storage, render_zoom)
        if engine is not None:
            return engine
    return UnavailableOcrEngine(_unavailable_reason(tesseract_path))


def build_runtime_ocr_engine(
    languages: tuple[str, ...] = (),
    storage=None,
    render_zoom: float | None = None,
    ttl_seconds: float = 30.0,
    tesseract_path: str | None = None,
    workers: int | None = None,
    backend: str | None = None,
) -> OcrEngine:
    """组合根使用的入口：状态与执行都随环境变化，无需重启进程。"""
    return RuntimeOcrEngine(
        lambda: build_ocr_engine(languages, storage, render_zoom, tesseract_path, workers, backend),
        ttl_seconds,
    )
