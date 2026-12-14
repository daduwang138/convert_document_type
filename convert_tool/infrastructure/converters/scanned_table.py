"""扫描件表格 → 可编辑 Word：按 OCR 文本框重建行列，而非整页逐行。

整页 OCR 会把表格线的竖线也当作 word（`|` / `】` 等），并把同一行的多个
单元格挤成一段，导致漏识与串列。这里改用区域级识别（`recognize_image_boxes`）
拿到每个文本块的坐标，再由 `build_matrix` 做行聚类与列切分。

引擎不支持区域级识别时，调用方应回退到 `OcrEditableDocxFallback`。
"""

from __future__ import annotations

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.ports import OcrEngine
from convert_tool.infrastructure.ocr.text_normalize import normalize_decimal_reads
from convert_tool.infrastructure.tables.image_table import (
    CellText,
    build_matrix_with_image,
    build_table_with_image,
)
from convert_tool.infrastructure.tables.pdf_rerender import make_renderers, open_document

from .contracts import ConversionContext

# 表格页单独用 200 dpi 渲染：144 dpi（zoom=2.0）下 1 px 细线几乎消失、8 pt 小字也认不准，
# 病历表单 p9 实测 200 dpi 的 cell CER 12.05%，144 dpi 崩到 77.11%。只影响扫描件表格
# 这条链路，普通扫描件仍按 Settings.ocr_render_zoom 走。
TABLE_RENDER_ZOOM = 200.0 / 72.0


def has_box_recognition(engine: OcrEngine) -> bool:
    """引擎是否支持带坐标的区域级识别。"""
    return callable(getattr(engine, "recognize_image_boxes", None))


def document_to_tables(
    engine: OcrEngine,
    images: list[bytes],
) -> list[list[list[str]]]:
    """逐页渲染图 → 区域 OCR → 行列矩阵；识别不出的页返回空表。"""
    if not has_box_recognition(engine):
        raise ConversionError("当前 OCR 引擎不支持区域级识别，无法重建表格")
    recognize = getattr(engine, "recognize_image_boxes")  # noqa: B009 - 可选方法不在 OcrEngine 协议中
    tables: list[list[list[str]]] = []
    for image in images:
        boxes = recognize(image)
        cells = [
            CellText(normalize_decimal_reads(box.text), box.bbox)
            for box in boxes
            if box.bbox is not None and box.text.strip()
        ]
        matrix = build_matrix_with_image(image, cells)
        tables.append(matrix)
    return tables


def render_document_images(context: ConversionContext, zoom: float = 2.0) -> list[bytes]:
    """把 PDF 每页渲染成 PNG 字节；复用 OCR 引擎的渲染语义。"""
    from convert_tool.infrastructure.ocr.engines import render_pages

    return render_pages(context.source_path, zoom=zoom)


class OcrTableDocxFallback:
    """扫描件 → 可编辑 Word（表格感知版）。

    有表格的页写成 Word 表格；没有表格的页写成段落。
    """

    def __init__(self, engine: OcrEngine, zoom: float = TABLE_RENDER_ZOOM) -> None:
        if not has_box_recognition(engine):
            raise ConversionError("当前 OCR 引擎不支持区域级识别，无法重建表格")
        self._engine = engine
        self._zoom = zoom

    def convert(self, context: ConversionContext) -> None:
        from docx import Document as DocxDocument

        images = render_document_images(context, self._zoom)
        context.abort_if_requested()

        # PDF 源可以按矢量层重出「干净整页图」和「逐格高清图」：前者救切表（细线被压缩糊掉
        # 时相邻两张表会并成一张），后者救认字（位图裁格只剩糊像素）。
        pages = open_document(context.source_path)
        renderers = []
        if pages is not None:
            for index in range(pages.page_count):
                try:
                    renderers.append(make_renderers(pages[index], self._zoom))
                except Exception:  # noqa: BLE001 - 单页渲染失败就退回不带重渲
                    renderers.append((None, None))
        if len(renderers) != len(images):
            renderers = []

        document = DocxDocument()
        recognize_boxes = getattr(self._engine, "recognize_image_boxes")  # noqa: B009 - 可选方法不在协议中
        try:
            for index, image in enumerate(images):
                try:
                    rerender, page_image = renderers[index] if renderers else (None, None)
                    boxes = recognize_boxes(image)
                    cells = [
                        CellText(normalize_decimal_reads(box.text), box.bbox)
                        for box in boxes
                        if box.bbox is not None and box.text.strip()
                    ]
                    matrix, merges = build_table_with_image(
                        image, cells, self._engine, rerender, page_image
                    )
                    if matrix:
                        table = document.add_table(rows=len(matrix), cols=len(matrix[0]))
                        for row_index, row in enumerate(matrix):
                            for column_index, value in enumerate(row):
                                table.cell(row_index, column_index).text = value
                        # 结构模型给出的跨行/跨列在 Word 里要真合并，否则会出现大片空格子
                        for r0, c0, r1, c1 in merges:
                            if r1 < len(matrix) and c1 < len(matrix[0]) and (r1 > r0 or c1 > c0):
                                table.cell(r0, c0).merge(table.cell(r1, c1))
                        continue
                    # 单栏普通文本页不是表格：按文本框的垂直顺序写段落，避免整页丢失。
                    for cell in sorted(cells, key=lambda item: (item.bbox[1], item.bbox[0])):
                        document.add_paragraph(cell.text.strip())
                finally:
                    # 表格分支会 continue，故用 finally 保证每页都上报进度。
                    context.progress((index + 1) * 100 / len(images) if images else 100)
            document.save(str(context.target_path))
        finally:
            if pages is not None:
                try:
                    pages.close()
                except Exception:  # noqa: BLE001
                    pass
