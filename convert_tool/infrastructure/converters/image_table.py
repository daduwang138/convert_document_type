"""表格截图 → Excel：OCR 重建行列后写 xlsx（每页一张表，逐 sheet）。

只做「结构化录入」这件事，不追求还原边框、合并单元格与字体样式。识别不出
规整行列时明确报错，而不是输出一个单列的空壳文件。
"""

from __future__ import annotations

import io
from pathlib import Path

from convert_tool.domain.exceptions import ConversionError

from ..image_support import open_image
from .contracts import MAX_IMAGE_FRAMES, ConversionContext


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


class ImageTableToXlsxConverter:
    def __init__(self, ocr_engine) -> None:
        self._engine = ocr_engine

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

        tables: list[list[list[str]]] = []
        for frame in _frame_images(context.source_path):
            try:
                boxes = recognize(frame)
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
