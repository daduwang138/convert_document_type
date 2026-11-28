"""可选 HEIC/HEIF 解码支持：只在真正读到图片时才注册 Pillow opener。"""

from __future__ import annotations

from pathlib import Path

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import FileFormat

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


def ensure_image_decodable(path: Path) -> None:
    """打开用户图片前调用：HEIC/HEIF 缺依赖时给出可执行的错误提示。"""
    if FileFormat.from_filename(path.name).value == "heic" and not register_heif_support():
        raise ConversionError(
            "缺少依赖 pillow-heif，无法读取 HEIC/HEIF 图片，请执行: pip install pillow-heif"
        )
