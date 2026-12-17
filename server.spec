"""浏览器模式打包配置：exe 内置 Python/依赖，web/ 与 storage/ 外置到同级目录。"""
import os
from importlib.util import find_spec
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

# PyInstaller 在 spec 命名空间注入 SPECPATH（spec 文件所在目录）。
SPEC_DIR = Path(SPECPATH).resolve()
block_cipher = None

# 运行时不需要的可选重依赖：公式模型（torch 约 800MB）、未被主链路使用的
# 科学计算/数据分析包与测试工具。scipy/pandas 会通过依赖被 PyInstaller
# 顺带收集约 80MB，但转换主链路没有直接导入它们；若后续功能新增导入需及时移出。
EXCLUDED = [
    "torch", "torchvision", "transformers", "tokenizers", "pix2tex",
    "scipy", "pandas",
    "matplotlib", "pytest", "mypy", "ruff", "IPython", "jupyter",
    "tkinter", "curses", "tornado",
]

# winrt OCR 的原生模块需要显式收集（Python 3.12 cp312 wheel）。
WINRT_MODULES = collect_submodules("winrt")

# pillow-heif 是延迟导入的可选依赖，PyInstaller 静态分析看不到，需显式收集原生库。
HEIF_DATAS, HEIF_BINARIES, HEIF_HIDDEN = (
    collect_all("pillow_heif") if find_spec("pillow_heif") else ([], [], [])
)

# 相机 RAW 解码（可选 [raw] extra，rawpy 内含 LibRaw LGPL-2.1 原生库）：
# 默认绿色版不强制；装了 rawpy 再打包时自动收集，未装则不纳入包体。
RAW_DATAS, RAW_BINARIES, RAW_HIDDEN = (
    collect_all("rawpy") if find_spec("rawpy") else ([], [], [])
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

# TableFormer（约 215 MB）默认不打包：运行期默认关闭（tableformer.is_enabled()
# 只在 CONVERT_TABLEFORMER=1 时开启），且 26 份公开样本实测当前接入的 cell CER
# 比 SLANet+ 更差（如 clean-200 由 30.43% 变 38.46%），默认精度路径本来就是
# 随包的 SLANet+。因此不打包 TableFormer 不降低默认转换精度；需要做实验时设置
# CONVERT_INCLUDE_TABLEFORMER=1 并配合运行期 CONVERT_TABLEFORMER=1。
# 原则：任何体积裁剪不得删除默认启用的精度模型/算法；只裁剪未使用依赖与
# 非文档链路的视频编解码 DLL。
TABLEFORMER_DIR = SPEC_DIR / "convert_tool" / "infrastructure" / "tables" / "models" / "tableformer"
INCLUDE_TABLEFORMER = os.getenv("CONVERT_INCLUDE_TABLEFORMER", "0").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}
TABLEFORMER_MODEL = (
    [(str(TABLEFORMER_DIR), "convert_tool/infrastructure/tables/models/tableformer")]
    if INCLUDE_TABLEFORMER and TABLEFORMER_DIR.is_dir()
    else []
)

# onnxruntime 的原生 dll 与 provider 库同样是包内数据，OCR 与表格模型共用。
ORT_DATAS, ORT_BINARIES, ORT_HIDDEN = (
    collect_all("onnxruntime") if find_spec("onnxruntime") else ([], [], [])
)

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=HEIF_BINARIES + RAW_BINARIES + RAPIDOCR_BINARIES + ORT_BINARIES,
    # web/ 外置到 exe 同级：main.py 在 frozen 模式下从 exe 目录定位。
    datas=HEIF_DATAS
    + RAW_DATAS
    + RAPIDOCR_DATAS
    + ORT_DATAS
    + TABLE_MODEL
    + TABLEFORMER_MODEL
    + [(str(Path(SPEC_DIR) / "web"), "web")],
    hiddenimports=WINRT_MODULES + HEIF_HIDDEN + RAW_HIDDEN + RAPIDOCR_HIDDEN + ORT_HIDDEN + [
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

# cv2 的 videoio ffmpeg DLL（两个版本合计约 69 MB）只服务视频读写，文档/图片/OCR
# 链路只用到图像编解码与处理；去掉后可正常 import cv2 与 imdecode/resize（已实测）。
DROP_BINARIES = {
    "opencv_videoio_ffmpeg500_64.dll",
    "opencv_videoio_ffmpeg510_64.dll",
}
a.binaries = [item for item in a.binaries if Path(item[0]).name not in DROP_BINARIES]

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
