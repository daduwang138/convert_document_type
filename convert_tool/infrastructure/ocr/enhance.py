"""OCR 前的红色印章抑制。

红色印章会让被压住的文字变红，普通灰度化仍保留红色暗值，导致 OCR 漏识或
乱码。红色在 R 通道是亮值、黑色文字在 R 通道仍是暗值，因此**用 R 通道当灰度**
能把印章"提亮"到接近背景，同时保留黑色文字。

为避免误伤彩色证件/图表：只有检测到显著红色区域才尝试 R 通道，并与原图结果
**择优**（综合分更高者胜），R 通道变差时自动退回原图，不产生回归。

被印章完全覆盖（连笔画都不再保留）的文字属于物理信息丢失，任何通道都救不回。
"""

from __future__ import annotations

import io
import math

import numpy as np
from PIL import Image

from convert_tool.domain.value_objects import OcrLine

# 红色判定：R 足够高且明显高于 G/B。
_RED_LEVEL = 140
_RED_DOMINANCE = 45
# 红色像素占比/绝对数达到该值才认为存在印章。
_MIN_RED_RATIO = 0.002
_MIN_RED_PIXELS = 400
RED_STAMP_NOTICE = (
    "检测到红色印章，已启用 R 通道去章并择优；若公章完全覆盖文字仍可能缺字，建议人工核对"
)


def to_array(image: bytes) -> np.ndarray:
    return np.array(Image.open(io.BytesIO(image)).convert("RGB"))


def _red_mask(array: np.ndarray) -> np.ndarray:
    red = array[:, :, 0].astype(np.int16)
    green = array[:, :, 1].astype(np.int16)
    blue = array[:, :, 2].astype(np.int16)
    return (red >= _RED_LEVEL) & (red - green >= _RED_DOMINANCE) & (red - blue >= _RED_DOMINANCE)


def red_ratio(array: np.ndarray) -> float:
    mask = _red_mask(array)
    return float(mask.sum()) / mask.size if mask.size else 0.0


def red_stamp_present(array: np.ndarray) -> bool:
    mask = _red_mask(array)
    count = int(mask.sum())
    return count >= _MIN_RED_PIXELS and count / mask.size >= _MIN_RED_RATIO


def safe_red_stamp(image: bytes) -> tuple[np.ndarray | None, bool]:
    """解码并判断红章；图像无法解析时返回 (None, False)，不阻断识别。"""
    try:
        array = to_array(image)
    except Exception:  # 损坏/非标准图像：跳过增强，按原图识别
        return None, False
    return array, red_stamp_present(array)


def to_red_channel(image: bytes) -> bytes:
    """R 通道灰度化后重新编码为 PNG。"""
    array = to_array(image)
    channel = array[:, :, 0]
    gray = np.dstack([channel, channel, channel]).astype(np.uint8)
    buffer = io.BytesIO()
    Image.fromarray(gray).save(buffer, format="PNG")
    return buffer.getvalue()


def score_lines(lines) -> float:
    """结果优劣分：字符数 × 置信度之和；漏行/乱码会显著拉低。"""
    return sum(
        len(line.text.strip()) * max(line.confidence, 0.01) for line in lines if line.text.strip()
    )


def choose_better(original, processed):
    """R 通道结果综合分更高才采用，否则保留原图，杜绝回归。"""
    return processed if score_lines(processed) > score_lines(original) else original


def has_red_stamp(image: bytes) -> bool:
    """字节入口（供工具/测试直接调用）。"""
    return red_stamp_present(to_array(image))


def suppress_red_stamp(image: bytes) -> bytes:
    """有红章则返回 R 通道图，否则原样返回（字节入口）。"""
    return to_red_channel(image) if has_red_stamp(image) else image


# 表格单元格裁剪图经常只有几十像素高。RapidOCR 对这种小图可能高置信度地
# 错误切行（实测 20px 中文会被拆成两段），先做高质量放大比低置信重试更直接。
_SMALL_TARGET_SHORT_SIDE = 128
_MAX_UPSCALE_FACTOR = 4
_MAX_UPSCALED_LONG_SIDE = 4096
_LOW_CONFIDENCE_RETRY = 0.90
_RETRY_LONG_SIDE_LIMIT = 2048


def image_size(image: bytes | np.ndarray) -> tuple[int, int] | None:
    """返回图像 ``(宽, 高)``；无法解码时返回 ``None``。"""
    try:
        if isinstance(image, np.ndarray):
            height, width = image.shape[:2]
            return int(width), int(height)
        with Image.open(io.BytesIO(image)) as opened:
            return int(opened.width), int(opened.height)
    except Exception:  # noqa: BLE001 - 增强失败不能阻断 OCR
        return None


def small_upscale_factor(size: tuple[int, int] | None) -> int:
    """小图放大倍数；已经足够大或放大后超像素上限时返回 1。"""
    if not size:
        return 1
    width, height = size
    if width <= 0 or height <= 0 or min(width, height) >= _SMALL_TARGET_SHORT_SIDE:
        return 1
    factor = min(
        _MAX_UPSCALE_FACTOR,
        math.ceil(_SMALL_TARGET_SHORT_SIDE / min(width, height)),
        int(_MAX_UPSCALED_LONG_SIDE // max(width, height)),
    )
    return max(1, factor)


def upscale_image(image: bytes, factor: int) -> bytes:
    """按整数倍 Lanczos 放大并重新编码 PNG；factor<=1 时原样返回。"""
    if factor <= 1:
        return image
    with Image.open(io.BytesIO(image)) as opened:
        converted = opened.convert("RGB")
        resized = converted.resize(
            (converted.width * factor, converted.height * factor),
            Image.Resampling.LANCZOS,
        )
        buffer = io.BytesIO()
        resized.save(buffer, format="PNG")
        return buffer.getvalue()


def prepare_small_image(image: bytes) -> tuple[bytes, int]:
    """小尺寸表格/单元格图先放大；返回 ``(图像字节, 实际倍数)``。"""
    factor = small_upscale_factor(image_size(image))
    if factor <= 1:
        return image, 1
    return upscale_image(image, factor), factor


def meaningful_lines(lines) -> list:
    return [line for line in lines if getattr(line, "text", "").strip()]


def average_confidence(lines) -> float | None:
    """有效行平均置信度；没有文本行时返回 ``None``。"""
    items = meaningful_lines(lines)
    if not items:
        return None
    return sum(float(getattr(line, "confidence", 1.0)) for line in items) / len(items)


def needs_detail_retry(lines) -> bool:
    """空结果或平均置信度偏低时，值得再放大识别一次。"""
    confidence = average_confidence(lines)
    return confidence is None or confidence < _LOW_CONFIDENCE_RETRY


def retry_upscale_factor(image: bytes, already_factor: int = 1) -> int:
    """低置信结果的二次放大倍数；大图不再翻倍，避免内存和预处理耗时失控。"""
    if already_factor >= 2:
        return 1
    size = image_size(image)
    if not size or max(size) > _RETRY_LONG_SIDE_LIMIT:
        return 1
    return 2


def scale_line_boxes(lines: tuple[OcrLine, ...] | list[OcrLine], factor: int):
    """把放大图上的坐标缩回原图坐标系；文本和置信度保持不变。"""
    if factor <= 1:
        return tuple(lines)
    scaled: list[OcrLine] = []
    for line in lines:
        bbox = line.bbox
        if bbox is not None:
            x0, y0, x1, y1 = bbox
            bbox = (x0 / factor, y0 / factor, x1 / factor, y1 / factor)
        scaled.append(OcrLine(text=line.text, bbox=bbox, confidence=float(line.confidence)))
    return tuple(scaled)
