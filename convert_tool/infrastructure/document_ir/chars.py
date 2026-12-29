"""文本层 rawdict 与 OCR 行结果到统一字符单元（CharBox）的转换（P1-03）。

- 文本层：直接读取 PyMuPDF ``rawdict`` 的逐字 ``bbox`` / ``origin`` 与所属 span 的
  字体、字号、颜色，基线精确，``size_is_estimated=False``。
- OCR：现有引擎只产出**行级** ``OcrLine``（行框 + 置信度），没有逐字框、字体、字号。
  这里按字宽权重把行框横向切分给各字符，以行框下沿近似基线、以字符框（行框）高度
  在 PDF 点下的高度估算字号；字体/颜色置为 ``None``，``size_is_estimated=True``，
  不伪装成精确排版信息。OCR 识别可能漏掉空格或出现个别错字，转换器如实保留识别文本，
  不拿原文本伪造 OCR 结果。
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable, Mapping
from typing import Any

from convert_tool.domain.value_objects import OcrGeometry, OcrLine, OcrPage

from .model import Box, CharBox, Source


def _advance_weight(char: str) -> float:
    """行内横向切分的近似字宽权重：全角 1.0、半角 0.55、空格 0.35、表意空格 1.0。"""
    if char == "\u3000":
        return 1.0
    if char.isspace():
        return 0.35
    if unicodedata.east_asian_width(char) in {"W", "F"}:
        return 1.0
    return 0.55


def chars_from_rawdict(rawdict: Mapping[str, Any]) -> tuple[CharBox, ...]:
    """把一页 PyMuPDF ``get_text("rawdict")`` 转成逐字单元（含空格，保持原始字符顺序）。"""
    result: list[CharBox] = []
    for block in rawdict.get("blocks", ()):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", ()):
            for span in line.get("spans", ()):
                font = span.get("font")
                size = span.get("size")
                color = span.get("color")
                for item in span.get("chars", ()):
                    text = item.get("c") or ""
                    bbox = item.get("bbox")
                    origin = item.get("origin")
                    if not text or not bbox or len(bbox) < 4:
                        continue
                    baseline = (
                        (
                            float(origin[0]),
                            float(origin[1]),
                        )
                        if origin and len(origin) >= 2
                        else (float(bbox[0]), float(bbox[3]))
                    )
                    result.append(
                        CharBox(
                            text=text,
                            box=Box(
                                float(bbox[0]),
                                float(bbox[1]),
                                float(bbox[2]),
                                float(bbox[3]),
                            ),
                            origin=baseline,
                            source=Source.TEXT_LAYER,
                            font=str(font) if font else None,
                            size=float(size) if size is not None else None,
                            color=int(color) if color is not None else None,
                            confidence=1.0,
                            size_is_estimated=False,
                        )
                    )
    return tuple(result)


def chars_from_ocr_line(line: OcrLine, geometry: OcrGeometry) -> tuple[CharBox, ...]:
    """把一条 OCR 行框按字宽权重拆成字符单元；坐标统一归一到 PDF 点。"""
    text = line.text or ""
    if not text or line.bbox is None:
        return ()
    x0, y0, x1, y1 = geometry.to_pdf_point(line.bbox)
    width = x1 - x0
    height = y1 - y0
    if width <= 0 or height <= 0:
        return ()

    weights = [_advance_weight(ch) for ch in text]
    total = sum(weights)
    result: list[CharBox] = []
    consumed = 0.0
    for index, (ch, weight) in enumerate(zip(text, weights, strict=True)):
        left = x0 + width * (consumed / total)
        consumed += weight
        right = x1 if index == len(text) - 1 else x0 + width * (consumed / total)
        result.append(
            CharBox(
                text=ch,
                box=Box(left, y0, right, y1),
                origin=(left, y1),  # 行框下沿近似基线
                source=Source.OCR,
                font=None,
                size=height,  # 用字符框（行框）在 PDF 点下的高度估算字号
                color=None,
                confidence=line.confidence,
                size_is_estimated=True,
            )
        )
    return tuple(result)


def chars_from_ocr_lines(lines: Iterable[OcrLine], geometry: OcrGeometry) -> tuple[CharBox, ...]:
    """按给定行序列顺序转换（需要阅读顺序时由调用方传入排好序的行）。"""
    result: list[CharBox] = []
    for line in lines:
        result.extend(chars_from_ocr_line(line, geometry))
    return tuple(result)


def chars_from_ocr_page(page: OcrPage) -> tuple[CharBox, ...]:
    """把一页 ``OcrPage`` 的 ``boxes`` 按页内既有顺序转为统一字符单元。"""
    return chars_from_ocr_lines(page.boxes, page.geometry)
