"""拍照/扫描件的透视（梯形）矫正。

手机斜着拍一页纸时，纸张在照片里是四边形：上边窄、下边宽，文字行整体
倾斜且行高不一致。OCR 对这种几何畸变很敏感——同一行被切成两段、行首
缩进错乱。这里先检测纸张四角，再把四边形透视变换成矩形，只做**几何**
矫正，不改亮度/对比度。

保守边界（宁可不动，也不能把正立页面拧歪）：

* 只在纸张轮廓显著（面积 ≥ 图像一半）且四角偏离外接矩形 ≥ 8 px 时矫正；
* 四角必须是凸四边形，内角与 90° 的最大偏差 ≥ 2°；
* 纸张外围背景需明显比纸张暗（桌面/地板），整幅白底扫描件不会被当成斜拍；
* 任一步失败（含未安装 OpenCV）原样返回，调用方再按综合分择优，不产生回归。
"""

from __future__ import annotations

import io
import math

import numpy as np
from PIL import Image

# 纸张亮度阈值：白纸在灰度上通常 ≥ 180。
_PAPER_LEVEL = 170
# 工作分辨率长边：先缩小再检测，四角坐标最后按比例还原。
_WORK_SIDE = 1000
# 四边形角点相对外接矩形的最小平均偏移（工作分辨率像素）。
_MIN_CORNER_SHIFT = 8.0
# 内角相对 90° 的最小最大偏差（度）。
_MIN_ANGLE_ERROR = 2.0
# 纸张面积至少占整图的比例。
_MIN_AREA_RATIO = 0.45
PERSPECTIVE_NOTICE = "检测到拍摄透视，已做梯形矫正并择优；如边缘仍歪斜建议重拍"


def _order_quad(points) -> np.ndarray:
    """把四个点排成 左上、右上、右下、左下。"""
    pts = np.asarray(points, dtype=np.float32).reshape(4, 2)
    sums = pts.sum(axis=1)
    diffs = pts[:, 0] - pts[:, 1]
    return np.array(
        [
            pts[int(np.argmin(sums))],
            pts[int(np.argmax(diffs))],
            pts[int(np.argmax(sums))],
            pts[int(np.argmin(diffs))],
        ],
        dtype=np.float32,
    )


def _quad_metrics(quad: np.ndarray, width: int, height: int) -> tuple[float, float, float]:
    """返回（面积占比, 角点平均偏移, 内角最大偏差）。"""
    area = 0.5 * abs(
        float(
            quad[0][0] * quad[1][1]
            - quad[1][0] * quad[0][1]
            + quad[1][0] * quad[2][1]
            - quad[2][0] * quad[1][1]
            + quad[2][0] * quad[3][1]
            - quad[3][0] * quad[2][1]
            + quad[3][0] * quad[0][1]
            - quad[0][0] * quad[3][1]
        )
    )
    ratio = area / float(max(width * height, 1))
    corners = np.array([[0, 0], [width, 0], [width, height], [0, height]], dtype=np.float32)
    shift = float(np.linalg.norm(quad - corners, axis=1).mean())
    worst = 0.0
    for index in range(4):
        prev_pt = quad[(index - 1) % 4]
        current = quad[index]
        next_pt = quad[(index + 1) % 4]
        v1 = prev_pt - current
        v2 = next_pt - current
        denominator = float(np.linalg.norm(v1) * np.linalg.norm(v2)) or 1.0
        cosine = float(np.dot(v1, v2)) / denominator
        angle = math.degrees(math.acos(max(-1.0, min(1.0, cosine))))
        worst = max(worst, abs(90.0 - angle))
    return ratio, shift, worst


def _surround_is_darker(gray: np.ndarray, quad: np.ndarray) -> bool:
    """四角外侧取小块背景，判断背景是否明显比纸张暗（排除白底扫描件）。"""
    height, width = gray.shape[:2]
    margin = max(4, int(min(width, height) * 0.03))
    samples: list[float] = []
    for x, y in quad:
        left = int(max(0, min(width - margin, x - margin)))
        top = int(max(0, min(height - margin, y - margin)))
        patch = gray[top : top + margin, left : left + margin]
        if patch.size:
            samples.append(float(patch.mean()))
    if not samples:
        return False
    return min(samples) < 205


def detect_page_quad(array: np.ndarray) -> np.ndarray | None:
    """检测纸张四边形（工作分辨率坐标）；不满足保守条件返回 None。"""
    try:
        import cv2
    except ImportError:  # 未安装 OpenCV：直接放弃，不做矫正
        return None
    gray = cv2.cvtColor(array, cv2.COLOR_RGB2GRAY)
    height, width = gray.shape[:2]
    scale = min(1.0, _WORK_SIDE / float(max(width, height, 1)))
    work = (
        cv2.resize(gray, (int(width * scale), int(height * scale)), interpolation=cv2.INTER_AREA)
        if scale < 1.0
        else gray
    )
    work_h, work_w = work.shape[:2]
    blurred = cv2.GaussianBlur(work, (5, 5), 0)
    _, mask = cv2.threshold(blurred, _PAPER_LEVEL, 255, cv2.THRESH_BINARY)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (15, 15))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    contour = max(contours, key=cv2.contourArea)
    perimeter = cv2.arcLength(contour, True)
    approx = cv2.approxPolyDP(contour, 0.02 * perimeter, True)
    if len(approx) != 4 or not cv2.isContourConvex(approx):
        return None
    quad = _order_quad(approx.reshape(4, 2))
    ratio, shift, angle_error = _quad_metrics(quad, work_w, work_h)
    if ratio < _MIN_AREA_RATIO or shift < _MIN_CORNER_SHIFT or angle_error < _MIN_ANGLE_ERROR:
        return None
    if not _surround_is_darker(work, quad):
        return None
    return quad / scale


def _target_size(quad: np.ndarray) -> tuple[int, int]:
    top = float(np.linalg.norm(quad[1] - quad[0]))
    bottom = float(np.linalg.norm(quad[2] - quad[3]))
    left = float(np.linalg.norm(quad[3] - quad[0]))
    right = float(np.linalg.norm(quad[2] - quad[1]))
    return max(int(round(max(top, bottom))), 1), max(int(round(max(left, right))), 1)


def warp_to_rectangle(array: np.ndarray, quad: np.ndarray) -> np.ndarray | None:
    """按四角把纸张透视变换为矩形。"""
    try:
        import cv2
    except ImportError:
        return None
    width, height = _target_size(quad)
    if width < 32 or height < 32:
        return None
    destination = np.array(
        [[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]], dtype=np.float32
    )
    matrix = cv2.getPerspectiveTransform(quad.astype(np.float32), destination)
    return cv2.warpPerspective(array, matrix, (width, height), flags=cv2.INTER_CUBIC)


def correct_perspective(image: bytes) -> tuple[bytes, bool]:
    """拍照件梯形矫正；返回（PNG 字节, 是否矫正）。失败时原样返回。"""
    try:
        array = np.array(Image.open(io.BytesIO(image)).convert("RGB"))
    except Exception:  # 损坏/非标准图像：不做几何处理
        return image, False
    try:
        quad = detect_page_quad(array)
        if quad is None:
            return image, False
        warped = warp_to_rectangle(array, quad)
    except Exception:  # 几何矫正失败不应中断 OCR
        return image, False
    if warped is None or warped.size == 0:
        return image, False
    buffer = io.BytesIO()
    Image.fromarray(warped).save(buffer, format="PNG")
    return buffer.getvalue(), True
