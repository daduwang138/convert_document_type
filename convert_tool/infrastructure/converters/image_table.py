"""表格截图 → Excel：OCR 重建行列后写 xlsx（每页一张表，逐 sheet）。

只做「结构化录入」这件事，不追求还原边框、合并单元格与字体样式。识别不出
规整行列时明确报错，而不是输出一个单列的空壳文件。
"""

from __future__ import annotations

import io
from pathlib import Path

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import OcrLine

from ..image_support import open_image, register_heif_support
from .contracts import MAX_IMAGE_FRAMES, ConversionContext
from .input_guard import guard_image

# 表格截图二次识别放大倍数：1x 下单个数字/小字号字（如只有「3」的序号格）检测器会漏，
# 1.5x 能检出。精度优先，多跑一遍 OCR 可接受；放大后最长边超过上限就跳过，避免大图吃内存。
TABLE_OCR_SCALE = 1.5
TABLE_OCR_MAX_EDGE = 6000
# 两次识别落在同一格的判定：交集占较小框面积的比例
SAME_CELL_OVERLAP = 0.5


def _frame_images(path: Path) -> list[bytes]:
    """单帧图片直接用原始字节；多页 TIFF/多帧图片逐帧转 PNG（无损）。"""
    from PIL import ImageSequence

    with open_image(path) as image:
        frame_count = getattr(image, "n_frames", 1)
        if frame_count > MAX_IMAGE_FRAMES:
            raise ConversionError(f"图片包含 {frame_count} 帧，超过识别上限 {MAX_IMAGE_FRAMES} 帧")
        if frame_count == 1:
            return [path.read_bytes()]
        frames: list[bytes] = []
        for frame in ImageSequence.Iterator(image):
            buffer = io.BytesIO()
            frame.save(buffer, format="PNG")
            frames.append(buffer.getvalue())
        return frames


def _area(bbox: tuple[float, float, float, float]) -> float:
    return max(bbox[2] - bbox[0], 0.0) * max(bbox[3] - bbox[1], 0.0)


def _overlap(
    first: tuple[float, float, float, float], second: tuple[float, float, float, float]
) -> float:
    width = max(0.0, min(first[2], second[2]) - max(first[0], second[0]))
    height = max(0.0, min(first[3], second[3]) - max(first[1], second[1]))
    smaller = min(_area(first), _area(second))
    return (width * height) / smaller if smaller > 0 else 0.0


def _upscaled_png(frame: bytes, scale: float) -> bytes | None:
    from PIL import Image

    register_heif_support()
    try:
        with Image.open(io.BytesIO(frame)) as image:
            rgb = image.convert("RGB")
            width, height = rgb.size
            if max(width, height) * scale > TABLE_OCR_MAX_EDGE:
                return None
            resized = rgb.resize(
                (round(width * scale), round(height * scale)), Image.Resampling.LANCZOS
            )
            buffer = io.BytesIO()
            resized.save(buffer, format="PNG")
            return buffer.getvalue()
    except Exception:  # 放大只用于补漏，任何解码异常都不应让主流程失败
        return None


def merge_ocr_lines(
    primary: list[OcrLine], secondary: list[OcrLine], scale: float
) -> list[OcrLine]:
    """合并 1x 与放大后的两遍识别：同一格只留文本更完整的那份，只补主识别漏掉的框。

    二次识别坐标除以 scale 还原到原图尺度。若一个二次框同时压到多个主框（两遍切分
    方式不同），保守跳过不合并，避免整行文字重复。
    """
    merged = [line for line in primary if line.bbox is not None]
    for line in secondary:
        if line.bbox is None or not line.text.strip():
            continue
        bbox = (
            line.bbox[0] / scale,
            line.bbox[1] / scale,
            line.bbox[2] / scale,
            line.bbox[3] / scale,
        )
        hits = [
            index
            for index, existing in enumerate(merged)
            if existing.bbox is not None and _overlap(existing.bbox, bbox) >= SAME_CELL_OVERLAP
        ]
        if not hits:
            merged.append(OcrLine(text=line.text, bbox=bbox, confidence=line.confidence))
        elif len(hits) == 1:
            index = hits[0]
            existing = merged[index]
            if len(line.text.strip()) > len(existing.text.strip()):
                merged[index] = OcrLine(
                    text=line.text, bbox=existing.bbox, confidence=line.confidence
                )
    return merged


def recognize_table_cells(recognize, frame: bytes) -> list[OcrLine]:
    """对单帧图片做 1x + 1.5x 两遍 OCR 并合并结果。"""
    primary = list(recognize(frame))
    upscaled = _upscaled_png(frame, TABLE_OCR_SCALE)
    if upscaled is None:
        return primary
    try:
        secondary = list(recognize(upscaled))
    except Exception:  # 二次识别失败只丢补漏机会，主结果照常使用
        return primary
    return merge_ocr_lines(primary, secondary, TABLE_OCR_SCALE)


class ImageTableToXlsxConverter:
    def __init__(self, ocr_engine) -> None:
        self._engine = ocr_engine

    @guard_image
    def convert(self, context: ConversionContext) -> None:
        import openpyxl
        from openpyxl.styles import Font

        from convert_tool.infrastructure.tables.image_table import (
            CellText,
            build_matrix_with_image,
        )

        status = getattr(self._engine, "status", None)
        if status is not None and not status.available:
            raise ConversionError(f"OCR 不可用：{status.reason}")

        recognize = getattr(self._engine, "recognize_image_boxes", None)
        if recognize is None:
            raise ConversionError("当前 OCR 引擎不支持表格图片识别")

        from convert_tool.infrastructure.ocr.curvature import correct_curvature
        from convert_tool.infrastructure.ocr.perspective import correct_perspective

        tables: list[list[list[str]]] = []
        for frame in _frame_images(context.source_path):
            # 斜拍/卷曲表格截图：先把纸张四边形拉正再矫正书脊弯曲，再切行列。
            frame, _perspective = correct_perspective(frame)
            frame, _curvature = correct_curvature(frame)
            try:
                boxes = recognize_table_cells(recognize, frame)
            except ConversionError:
                raise
            except Exception as error:  # 引擎内部异常统一转成业务错误
                raise ConversionError(f"表格识别失败: {error}") from error
            cells = [CellText(box.text, box.bbox) for box in boxes if box.bbox is not None]
            matrix = build_matrix_with_image(frame, cells)
            if matrix:
                tables.append(matrix)

        if not tables:
            raise ConversionError(
                "未识别到表格结构：请确认截图/照片包含对齐的行列，"
                "倾斜、反光或文字过小的图片识别率会明显下降"
            )

        workbook = openpyxl.Workbook()
        workbook.remove(workbook.active)
        for index, matrix in enumerate(tables, start=1):
            sheet = workbook.create_sheet(title=f"表格{index}")
            for row in matrix:
                sheet.append(row)
            for column in range(1, len(matrix[0]) + 1):
                sheet.column_dimensions[openpyxl.utils.get_column_letter(column)].width = 18
            for cell in sheet[1]:
                cell.font = Font(bold=True)
        workbook.save(str(context.target_path))
