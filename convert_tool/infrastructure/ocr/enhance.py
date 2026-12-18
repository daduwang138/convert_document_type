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

import numpy as np
from PIL import Image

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
