# -*- mode: python ; coding: utf-8 -*-
"""桌面版打包配置：exe 同级外置 web/ 与 storage/，便于更新与持久化任务数据。"""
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

a = Analysis(
    ["desktop.py"],
    pathex=[],
    binaries=HEIF_BINARIES,
    # web/ 需外置到 exe 同级，desktop.py 运行时按 frozen 路径读取 desktop.html。
    # 用绝对路径，避免 spec 工作目录差异导致收集失败。
    datas=HEIF_DATAS + [(str(Path(SPEC_DIR) / "web"), "web")],
    hiddenimports=WINRT_MODULES + HEIF_HIDDEN + [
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
    name="文档格式转换器",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,           # 图形界面，无控制台窗口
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
    name="文档格式转换器",
)
