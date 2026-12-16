"""HEIC/HEIF 解码：Pillow 需要 pillow-heif 注册 opener 才能读这类容器。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from convert_tool.domain.exceptions import ConversionError

_HEIF_SUFFIXES = frozenset({".heic", ".heif"})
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


def open_image(path: Path) -> Any:
    """打开图片的统一入口，转换器一律走这里。

    新增读取点若直接 `Image.open`，会漏掉 HEIF opener 注册；集中在此处可避免这种漏调。
    """
    from PIL import Image, UnidentifiedImageError

    ready = register_heif_support()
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
