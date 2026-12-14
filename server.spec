"""浏览器模式打包配置：exe 内置 Python/依赖，web/ 与 storage/ 外置到同级目录。"""
from importlib.util import find_spec
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

# PyInstaller 在 spec 命名空间注入 SPECPATH（spec 文件所在目录）。
SPEC_DIR = Path(SPECPATH).resolve()
block_cipher = None

# 运行时不需要的可选重依赖：公式模型（torch 约 800MB）与测试工具。
EXCLUDED = [
    "torch", "torchvision", "transformers", "tokenizers", "pix2tex",
    "matplotlib", "pytest", "mypy", "ruff", "IPython", "jupyter",
    "tkinter", "curses", "tornado",
]

# winrt OCR 的原生模块需要显式收集（Python 3.12 cp312 wheel）。
WINRT_MODULES = collect_submodules("winrt")

# pillow-heif 是延迟导入的可选依赖，PyInstaller 静态分析看不到，需显式收集原生库。
HEIF_DATAS, HEIF_BINARIES, HEIF_HIDDEN = (
    collect_all("pillow_heif") if find_spec("pillow_heif") else ([], [], [])
)

# rapidocr_onnxruntime 的 config.yaml 与 models/*.onnx 是包内数据文件，静态分析不收，
# 漏了会在扫描件 OCR 时报 "No such file or directory: ...config.yaml"。
RAPIDOCR_DATAS, RAPIDOCR_BINARIES, RAPIDOCR_HIDDEN = (
    collect_all("rapidocr_onnxruntime") if find_spec("rapidocr_onnxruntime") else ([], [], [])
)

# 表格结构模型（SLANet+，7.4 MB）随包分发：离线可用，不联网下载权重。
TABLE_MODEL = [
    (
        str(SPEC_DIR / "convert_tool" / "infrastructure" / "tables" / "models" / "slanet-plus.onnx"),
        "convert_tool/infrastructure/tables/models",
    )
]

# onnxruntime 的原生 dll 与 provider 库同样是包内数据，OCR 与表格模型共用。
ORT_DATAS, ORT_BINARIES, ORT_HIDDEN = (
    collect_all("onnxruntime") if find_spec("onnxruntime") else ([], [], [])
)

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=HEIF_BINARIES + RAPIDOCR_BINARIES + ORT_BINARIES,
    # web/ 外置到 exe 同级：main.py 在 frozen 模式下从 exe 目录定位。
    datas=HEIF_DATAS + RAPIDOCR_DATAS + ORT_DATAS + TABLE_MODEL + [(str(Path(SPEC_DIR) / "web"), "web")],
    hiddenimports=WINRT_MODULES + HEIF_HIDDEN + RAPIDOCR_HIDDEN + ORT_HIDDEN + [
        "winrt.windows.media.ocr",
        "winrt.windows.graphics.imaging",
        "winrt.windows.storage.streams",
        "uvicorn.logging",
        "uvicorn.loops.auto",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.websockets.auto",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDED,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="文档转换服务",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,           # 保留控制台：关窗即停服务，也便于看启动错误
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="文档转换服务",
)
