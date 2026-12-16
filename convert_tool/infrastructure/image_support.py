"""图片读取统一入口：HEIC/HEIF 与相机 RAW 的特殊解码都在这里收口。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from convert_tool.domain.exceptions import ConversionError

_HEIF_SUFFIXES = frozenset({".heic", ".heif"})
_RAW_SUFFIXES = frozenset(
    {
        ".3fr",
        ".ari",
        ".arw",
        ".bay",
        ".cr2",
        ".cr3",
        ".crw",
        ".dcr",
        ".dng",
        ".erf",
        ".fff",
        ".iiq",
        ".k25",
        ".kdc",
        ".mef",
        ".mos",
        ".mrw",
        ".nef",
        ".nrw",
        ".orf",
        ".ori",
        ".pef",
        ".raf",
        ".raw",
        ".rw2",
        ".rwl",
        ".rwz",
        ".sr2",
        ".srf",
        ".srw",
        ".x3f",
    }
)
_heif_registered = False


def register_heif_support() -> bool:
    """注册 pillow-heif 的 Pillow opener；返回本机是否具备该能力。"""
    global _heif_registered
    if _heif_registered:
        return True
    try:
        from pillow_heif import register_heif_opener
    except ImportError:
        return False
    register_heif_opener()
    _heif_registered = True
    return True


def heif_encoder_available() -> bool:
    """当前环境是否具备 HEIC 编码器（pillow-heif 版本可能只带解码器）。"""
    if not register_heif_support():
        return False
    try:
        import pillow_heif

        info = pillow_heif.libheif_info()
    except Exception:
        return False
    return bool(info.get("encoders")) if isinstance(info, dict) else False


def raw_support_available() -> bool:
    """本机是否装了 rawpy（相机 RAW 解码的可选依赖）。"""
    from importlib.util import find_spec

    return find_spec("rawpy") is not None


def _open_raw(path: Path) -> Any:
    """用 rawpy/LibRaw 解码相机 RAW，输出全分辨率 sRGB 8-bit RGB 图。

    后处理口径固定为相机白平衡 + sRGB + 全尺寸去马赛克，不做自动曝光改写，
    避免不同相机的 RAW 解码结果出现明显色偏或尺寸被 half_size 缩小。
    """
    try:
        import rawpy
    except ImportError as error:
        raise ConversionError(
            "缺少依赖 rawpy，无法读取相机 RAW 图片，请执行: pip install rawpy"
        ) from error

    from PIL import Image

    try:
        with rawpy.imread(str(path)) as raw:
            pixels = raw.postprocess(
                use_camera_wb=True,
                output_color=rawpy.ColorSpace.sRGB,
                output_bps=8,
                half_size=False,
            )
    except FileNotFoundError as error:
        raise ConversionError(f"图片文件不存在：{path.name}") from error
    except Exception as error:
        raise ConversionError(
            f"无法读取相机 RAW 图片「{path.name}」：文件已损坏或该相机格式不受支持"
        ) from error
    image = Image.fromarray(pixels, "RGB")
    image.format = "RAW"
    return image


def open_image(path: Path) -> Any:
    """打开图片的统一入口，转换器一律走这里。

    新增读取点若直接 `Image.open`，会漏掉 HEIF opener 注册；集中在此处可避免这种漏调。
    相机 RAW 由 rawpy/LibRaw 先行解码，先转化为普通 Pillow 图像再走后续转换。
    """
    from PIL import Image, UnidentifiedImageError

    # 即使源是 RAW 也要注册 HEIF opener，否则后续保存 HEIC/AVIF 时 Pillow
    # 可能找不到 HEIF 编码器（pillow-heif 的 save handler 随 opener 一起注册）。
    ready = register_heif_support()
    if path.suffix.lower() in _RAW_SUFFIXES:
        return _open_raw(path)
    try:
        return Image.open(path)
    except UnidentifiedImageError as error:
        # 扩展名只用于增强报错文案，解码策略由 Pillow 实际识别到的格式决定。
        if not ready and path.suffix.lower() in _HEIF_SUFFIXES:
            raise ConversionError(
                "缺少依赖 pillow-heif，无法读取 HEIC/HEIF 图片，请执行: pip install pillow-heif"
            ) from error
        raise ConversionError(
            f"无法读取图片「{path.name}」：文件为空、已损坏或不是有效的图片"
        ) from error
    except FileNotFoundError as error:
        raise ConversionError(f"图片文件不存在：{path.name}") from error
    except OSError as error:
        raise ConversionError(f"无法读取图片「{path.name}」：文件已损坏或无法解码") from error
