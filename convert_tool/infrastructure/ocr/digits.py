"""手写/印刷数字字段的校验与恢复。

OCR 对手写数字常出现「7→1」这类单字符误识，普通重试不会自愈。但身份证号
（GB 11643）自带校验位：错误号码几乎必然校验失败。据此可以：
1. 检测：找出校验失败的 18 位号码；
2. 恢复：对该行区域做「放大 + 二值化」多版本重识别，取**校验通过**的版本。

只采纳校验通过的候选，宁可不改也不写错，避免把对的改错。对无校验算法的
字段（金额、日期）不做猜测，交给置信度门禁提示人工核对。
"""

from __future__ import annotations

import io
import re
from dataclasses import replace

import numpy as np
from PIL import Image

_RESAMPLE = getattr(Image, "Resampling", Image).LANCZOS

_ID_WEIGHTS = (7, 9, 10, 5, 8, 4, 2, 1, 6, 3, 7, 9, 10, 5, 8, 4, 2)
_ID_CHECK = "10X98765432"

# 18 位身份证号，容忍 OCR 在数字间插入的空白。
_ID_PATTERN = r"\d{17}[\dXx]"
# OCR 噪声：手写号码常被插入 %、·、- 等非数字噪声，需容忍后再取数字。
_NOISY_ID = re.compile(r"[\dXx\s%．·_\-]{16,28}")
_NOISE = re.compile(r"[^0-9Xx]")


def validate_id_card(number: str) -> bool:
    """GB 11643 校验：前 17 位加权和对 11 取模得校验码。"""
    candidate = "".join(number.split()).upper()
    if len(candidate) != 18 or not candidate[:17].isdigit():
        return False
    total = sum(int(candidate[i]) * _ID_WEIGHTS[i] for i in range(17))
    return _ID_CHECK[total % 11] == candidate[17]


def _candidates(text: str) -> list[str]:
    """从一行里抽出所有 18 位号码候选（容忍 OCR 插入的空白与 % 等噪声）。"""
    candidates: list[str] = []
    for match in _NOISY_ID.finditer(text):
        digits = _NOISE.sub("", match.group(0))
        if len(digits) >= 18:
            candidates.append(digits[:18])
    return candidates


def id_spans(text: str) -> list[tuple[int, int, str]]:
    """返回 (起, 止, 归一化号码)：用于把原文里的噪声号码整段替换掉。"""
    spans: list[tuple[int, int, str]] = []
    for match in _NOISY_ID.finditer(text):
        digits = _NOISE.sub("", match.group(0))
        if len(digits) >= 18:
            spans.append((match.start(), match.end(), digits[:18]))
    return spans


def ids_in(text: str) -> list[str]:
    return _candidates(text)


def _variants(image: np.ndarray, bbox: tuple[float, float, float, float]):
    """对裁剪区域生成多个放大/二值化版本，覆盖不同笔画深浅。"""
    x0, y0, x1, y1 = (int(v) for v in bbox)
    pad = 10
    h, w = image.shape[:2]
    crop = image[max(0, y0 - pad) : min(h, y1 + pad), max(0, x0 - pad) : min(w, x1 + pad)]
    if crop.size == 0:
        return
    for scale in (2, 3, 4):
        enlarged = Image.fromarray(crop).resize(
            (crop.shape[1] * scale, crop.shape[0] * scale), _RESAMPLE
        )
        yield np.array(enlarged.convert("RGB"))
    gray = np.array(Image.fromarray(crop).convert("L"))
    for threshold in (150, 170, 190):
        binary = np.where(gray < threshold, 0, 255).astype(np.uint8)
        rgb = np.dstack([binary, binary, binary])
        enlarged = Image.fromarray(rgb).resize((rgb.shape[1] * 3, rgb.shape[0] * 3), _RESAMPLE)
        yield np.array(enlarged)


def recover_id_number(
    image: np.ndarray,
    bbox: tuple[float, float, float, float],
    ocr_texts,
) -> str | None:
    """在该行区域上多版本重识别，返回第一个校验通过的 18 位号码。"""
    for variant in _variants(image, bbox):
        texts = ocr_texts(variant)
        for text in texts:
            for candidate in ids_in(text):
                if validate_id_card(candidate):
                    return candidate
    return None


def replace_number(text: str, original: str, corrected: str) -> str:
    """把行内识别错的号码（含其中空白）替换成纠正后的号码，保留其余文字。"""
    pattern = r"\s*".join(re.escape(char) for char in original)
    return re.sub(pattern, corrected, text, count=1)


def array_to_png(array: np.ndarray) -> bytes:
    buffer = io.BytesIO()
    Image.fromarray(array).save(buffer, format="PNG")
    return buffer.getvalue()


def recover_lines(lines, image: np.ndarray, ocr_texts):
    """对身份证号行做清洗与纠正；返回（处理后行, 纠正数）。

    1) 归一化后校验通过 → 说明数字本身正确，只需清掉 OCR 插入的空格/噪声字符；
    2) 校验失败 → 多版本重识别，只采纳校验通过的候选；都不通过则保持原样。
    """
    corrected = 0
    result = []
    for line in lines:
        text = line.text
        spans = id_spans(text)
        if spans:
            start, end, number = spans[0]
            if validate_id_card(number):
                if text[start:end] != number:  # 仅清噪声，数字不变
                    text = text[:start] + number + text[end:]
                    line = replace(line, text=text)
                    corrected += 1
            elif line.bbox is not None:
                recovered = recover_id_number(image, line.bbox, ocr_texts)
                if recovered and validate_id_card(recovered):
                    text = text[:start] + recovered + text[end:]
                    line = replace(line, text=text)
                    corrected += 1
        result.append(line)
    return tuple(result), corrected
