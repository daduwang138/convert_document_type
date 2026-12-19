"""扫描件页面弯曲 / 书脊卷曲的纵向矫正。

书脊装订、纸张卷边或手机俯拍弯曲页时，同一行文字在不同横向位置会上下起伏：
行首与行尾不在同一基线上，OCR 容易把一行切成多段、表格横线变斜。这里不依赖
深度模型，而是用**文本行投影**估计每个竖条的纵向位移：

1. 二值化取墨迹，把页面沿 x 轴切成若干竖条；
2. 对每条竖条做水平投影（每一行像素的墨迹占比），平滑后得到该竖条的文字带曲线；
3. 以页面中轴竖条为基准，逐条左右追踪相邻竖条的投影纵向偏移（搜索范围限制在
   半个行距内，避免跳到相邻文字行）；
4. 对偏移去掉线性倾斜分量，只保留非线性弯曲量；幅度足够大且平滑时才做
   `cv2.remap` 逐列纵向位移，页面尺寸不变；直页/白底扫描/图片页不动。

保守边界（宁可不动，也不把正常页面拧歪）：
* 页面需有文本行（投影主峰 ≥5 个）且墨迹占比在 0.3%–45%；
* 有效竖条覆盖 ≥45%，中轴基准与竖条相关性中位数 ≥0.25；
* 去线性后的弯曲幅度 ≥ 0.3% 页高，且相邻竖条偏移跳变不超过 1.5% 页高；
* 任一步失败（含未安装 OpenCV）原样返回，由调用方择优，不产生回归。
"""

from __future__ import annotations

import io

import numpy as np
from PIL import Image

# 分析工作分辨率：长边缩到约 1000 px，位移最后按比例映射回原图。
_WORK_SIDE = 1000
# 竖向切条数量与每条的墨迹占比门槛。
_STRIPS = 24
_MIN_INK_RATIO = 0.003
_MAX_INK_RATIO = 0.45
# 至少多少个有效竖条才估计弯曲。
_MIN_VALID_STRIPS = 10
# 中轴竖条与其它竖条投影相关系数中位数下限。
_MIN_CORR = 0.25
# 至少检测到多少条文字带才说明这是文本页而非整页图片。
_MIN_TEXT_BANDS = 5
# 去线性后的最小/最大弯曲幅度（占工作高度比例）。
_MIN_AMPLITUDE_RATIO = 0.003
_MAX_AMPLITUDE_RATIO = 0.10
# 相邻竖条偏移最大跳变（占工作高度比例）。
_MAX_STEP_RATIO = 0.015
CURVATURE_NOTICE = "检测到页面弯曲/书脊卷曲，已做纵向矫正并择优；如边缘仍弯曲建议重新扫描"


def _smooth_profile(profile: np.ndarray) -> np.ndarray:
    """一维高斯平滑（核宽约 3 px），避免字符笔画噪声干扰峰值追踪。"""
    kernel = np.array([1.0, 2.0, 3.0, 2.0, 1.0], dtype=np.float32)
    kernel /= kernel.sum()
    return np.convolve(profile.astype(np.float32), kernel, mode="same")


def _count_text_bands(profile: np.ndarray) -> int:
    """统计水平投影中的主峰数量，粗略确认页面有足够多文字行。"""
    profile = _smooth_profile(profile)
    maximum = float(profile.max()) if profile.size else 0.0
    if maximum <= 0:
        return 0
    threshold = maximum * 0.15
    min_distance = max(4, int(round(len(profile) / 90.0)))
    peaks: list[int] = []
    for index in range(1, len(profile) - 1):
        if profile[index] < threshold:
            continue
        if profile[index] < profile[index - 1] or profile[index] <= profile[index + 1]:
            continue
        if peaks and index - peaks[-1] < min_distance:
            if profile[index] > profile[peaks[-1]]:
                peaks[-1] = index
            continue
        peaks.append(index)
    return len(peaks)


def _normalize_profile(profile: np.ndarray) -> np.ndarray:
    centered = profile.astype(np.float32) - float(profile.mean())
    scale = float(np.std(centered))
    if scale <= 1e-6:
        return np.zeros_like(centered)
    return centered / scale


def _best_shift(
    reference: np.ndarray,
    profile: np.ndarray,
    previous: int,
    max_step: int,
) -> tuple[int, float]:
    """在 previous±max_step 内找 profile 相对 reference 的纵向位移与相关系数。"""
    height = reference.shape[0]
    best_shift = previous
    best_corr = -2.0
    for shift in range(previous - max_step, previous + max_step + 1):
        start = max(0, -shift)
        end = min(height, height - shift)
        if end - start < max(8, height // 8):
            continue
        left = reference[start:end]
        right = profile[start + shift : end + shift]
        denominator = float(np.linalg.norm(left) * np.linalg.norm(right))
        if denominator <= 1e-6:
            continue
        corr = float(np.dot(left, right)) / denominator
        if corr > best_corr:
            best_corr = corr
            best_shift = shift
    return best_shift, best_corr


def estimate_curvature(array: np.ndarray) -> np.ndarray | None:
    """返回按竖条中心采样的纵向弯曲位移（工作分辨率 px，原图高度方向）。

    只返回去掉线性倾斜后的非线性弯曲量；不满足保守条件返回 None。
    """
    try:
        import cv2
    except ImportError:
        return None
    if array.ndim == 2:
        gray = array
    else:
        gray = cv2.cvtColor(array, cv2.COLOR_RGB2GRAY)
    height, width = gray.shape[:2]
    if height < 64 or width < 64:
        return None
    # 整页普遍很暗（照片主体）时不当作纸张文本页，避免误检。
    if float(np.median(gray)) < 120:
        return None
    scale = min(1.0, _WORK_SIDE / float(max(height, width)))
    work_h = max(1, int(round(height * scale)))
    work_w = max(1, int(round(width * scale)))
    work = cv2.resize(gray, (work_w, work_h), interpolation=cv2.INTER_AREA) if scale < 1.0 else gray
    blurred = cv2.GaussianBlur(work, (3, 3), 0)
    _, binary = cv2.threshold(blurred, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    ink = binary > 0
    ink_ratio = float(ink.mean())
    if ink_ratio < _MIN_INK_RATIO or ink_ratio > _MAX_INK_RATIO:
        return None
    row_profile = ink.mean(axis=1)
    if _count_text_bands(row_profile) < _MIN_TEXT_BANDS:
        return None

    edges = np.linspace(0, work_w, _STRIPS + 1, dtype=int)
    profiles: list[np.ndarray | None] = []
    centers: list[float] = []
    for index in range(_STRIPS):
        x0 = int(edges[index])
        x1 = int(edges[index + 1])
        if x1 - x0 < 4:
            profiles.append(None)
            centers.append((x0 + x1) / 2.0)
            continue
        strip = ink[:, x0:x1]
        if float(strip.mean()) < _MIN_INK_RATIO:
            profiles.append(None)
        else:
            profiles.append(_smooth_profile(strip.mean(axis=1)))
        centers.append((x0 + x1) / 2.0)

    valid_indices = [index for index, profile in enumerate(profiles) if profile is not None]
    if len(valid_indices) < _MIN_VALID_STRIPS:
        return None
    center_index = min(valid_indices, key=lambda index: abs(index - _STRIPS / 2.0))
    reference_profile = profiles[center_index]
    assert reference_profile is not None
    reference = _normalize_profile(reference_profile)
    if float(np.linalg.norm(reference)) <= 1e-6:
        return None
    max_step = max(4, int(round(work_h * 0.025)))
    shifts: dict[int, int] = {center_index: 0}
    correlations: list[float] = []
    for direction in (-1, 1):
        previous = 0
        index = center_index + direction
        while 0 <= index < _STRIPS:
            profile = profiles[index]
            if profile is not None:
                normalized = _normalize_profile(profile)
                if float(np.linalg.norm(normalized)) > 1e-6:
                    shift, corr = _best_shift(reference, normalized, previous, max_step)
                    shifts[index] = shift
                    correlations.append(corr)
                    previous = shift
            index += direction
    if len(shifts) < _MIN_VALID_STRIPS or not correlations:
        return None
    if float(np.median(correlations)) < _MIN_CORR:
        return None

    # 按竖条顺序做连续性检查：跳变太大说明追踪跳到了相邻文字行，直接放弃。
    ordered = sorted(shifts)
    values = np.array([shifts[index] for index in ordered], dtype=np.float32)
    max_jump = max(1, int(round(work_h * _MAX_STEP_RATIO)))
    if float(np.max(np.abs(np.diff(values)))) > max_jump:
        return None
    x_values = np.array([centers[index] for index in ordered], dtype=np.float32)
    slope, intercept = np.polyfit(x_values, values, 1)
    residual = values - (slope * x_values + intercept)
    amplitude = float(np.max(np.abs(residual)))
    if amplitude < max(2.5, work_h * _MIN_AMPLITUDE_RATIO):
        return None
    if amplitude > work_h * _MAX_AMPLITUDE_RATIO:
        return None
    # 把去线性后的弯曲量插值到每个竖条中心，返回工作分辨率位移向量。
    full_centers = np.array(centers, dtype=np.float32)
    full_residual = np.interp(full_centers, x_values, residual).astype(np.float32)
    return full_residual


def correct_curvature(image: bytes) -> tuple[bytes, bool]:
    """页面弯曲/书脊卷曲纵向矫正；返回（PNG 字节, 是否矫正）。失败时原样返回。"""
    try:
        array = np.array(Image.open(io.BytesIO(image)).convert("RGB"))
    except Exception:  # 损坏/非标准图像：不做几何处理
        return image, False
    try:
        import cv2
    except ImportError:
        return image, False
    try:
        residual = estimate_curvature(array)
        if residual is None:
            return image, False
        height, width = array.shape[:2]
        scale = min(1.0, _WORK_SIDE / float(max(height, width)))
        work_scale_y = height / float(max(1, int(round(height * scale))))
        edges = np.linspace(0, width, _STRIPS + 1)
        centers = ((edges[:-1] + edges[1:]) / 2.0).astype(np.float32)
        full_residual = residual * work_scale_y
        columns = np.arange(width, dtype=np.float32)
        curve = np.interp(columns, centers, full_residual).astype(np.float32)
        map_x, map_y = np.meshgrid(columns, np.arange(height, dtype=np.float32))
        map_y = map_y + curve[np.newaxis, :]
        corrected = cv2.remap(
            array,
            map_x.astype(np.float32),
            map_y.astype(np.float32),
            interpolation=cv2.INTER_CUBIC,
            borderMode=cv2.BORDER_REPLICATE,
        )
    except Exception:  # 几何矫正失败不应中断 OCR
        return image, False
    if corrected.size == 0:
        return image, False
    buffer = io.BytesIO()
    Image.fromarray(corrected).save(buffer, format="PNG")
    return buffer.getvalue(), True
