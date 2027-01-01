"""扫描件表格 → 可编辑 Word：按 OCR 文本框重建行列，而非整页逐行。

整页 OCR 会把表格线的竖线也当作 word（`|` / `】` 等），并把同一行的多个
单元格挤成一段，导致漏识与串列。这里改用区域级识别（`recognize_image_boxes`）
拿到每个文本块的坐标，再由 `build_matrix` 做行聚类与列切分。

引擎不支持区域级识别时，调用方应回退到 `OcrEditableDocxFallback`。
"""

from __future__ import annotations

import io
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.ports import OcrEngine
from convert_tool.infrastructure.ocr.text_normalize import normalize_decimal_reads
from convert_tool.infrastructure.tables.image_table import (
    CellText,
    TableLayout,
    build_matrix_with_image,
    build_table_layout_with_image,
)
from convert_tool.infrastructure.tables.pdf_rerender import (
    has_vector_layer,
    make_cell_renderer,
    make_renderers,
    open_document,
    render_page_png,
)

from .contracts import ConversionContext

# 表格页单独用 200 dpi 渲染：144 dpi（zoom=2.0）下 1 px 细线几乎消失、8 pt 小字也认不准，
# 病历表单 p9 实测 200 dpi 的 cell CER 12.05%，144 dpi 崩到 77.11%。只影响扫描件表格
# 这条链路，普通扫描件仍按 Settings.ocr_render_zoom 走。
TABLE_RENDER_ZOOM = 200.0 / 72.0
_MARGIN_CM = 1.2


def _twips(emu: int) -> int:
    """python-docx 的 EMU → OOXML twip（1 twip = 635 EMU）。"""
    return max(1, int(emu / 635))


def _set_cell_width(cell, width_emu: int) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tc_pr = cell._tc.get_or_add_tcPr()
    node = tc_pr.find(qn("w:tcW"))
    if node is None:
        node = OxmlElement("w:tcW")
        tc_pr.append(node)
    node.set(qn("w:w"), str(_twips(width_emu)))
    node.set(qn("w:type"), "dxa")


def _set_table_width(table, width_emu: int) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tbl_pr = table._tbl.tblPr
    node = tbl_pr.find(qn("w:tblW"))
    if node is None:
        node = OxmlElement("w:tblW")
        tbl_pr.append(node)
    node.set(qn("w:w"), str(_twips(width_emu)))
    node.set(qn("w:type"), "dxa")


def _set_cell_margins(
    table, top: int = 30, bottom: int = 30, left: int = 50, right: int = 50
) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    tbl_pr = table._tbl.tblPr
    margins = tbl_pr.find(qn("w:tblCellMar"))
    if margins is None:
        margins = OxmlElement("w:tblCellMar")
        tbl_pr.append(margins)
    for side, value in (("top", top), ("bottom", bottom), ("left", left), ("right", right)):
        node = OxmlElement(f"w:{side}")
        node.set(qn("w:w"), str(value))
        node.set(qn("w:type"), "dxa")
        margins.append(node)


def _configure_section(
    section, width_cm: float, height_cm: float, margin_cm: float = _MARGIN_CM
) -> None:
    from docx.enum.section import WD_ORIENT
    from docx.shared import Cm

    section.orientation = WD_ORIENT.LANDSCAPE if width_cm > height_cm else WD_ORIENT.PORTRAIT
    section.page_width = Cm(width_cm)
    section.page_height = Cm(height_cm)
    for attr in ("top_margin", "bottom_margin", "left_margin", "right_margin"):
        setattr(section, attr, Cm(margin_cm))


def _page_size_cm(page) -> tuple[float, float]:
    rect = page.rect
    width, height = rect.width, rect.height
    if getattr(page, "rotation", 0) in (90, 270):
        width, height = height, width
    return width * 2.54 / 72.0, height * 2.54 / 72.0


def _table_bounds(image_bytes: bytes, matrix: list[list[str]]):
    """返回 (left, top, right, bottom) 像素边界与 PIL 图，用于区分表外标题/页脚。"""
    try:
        from PIL import Image

        from convert_tool.infrastructure.tables import ruling_grid

        opened = Image.open(io.BytesIO(image_bytes))
        opened.load()
        image = opened.convert("RGB")
    except Exception:  # 坏图就不做表外切分
        return None, None
    thresholds = [
        ruling_grid.INK_THRESHOLD,
        ruling_grid.FAINT_INK_THRESHOLD,
        ruling_grid._adaptive_faint_threshold(image),
    ]
    fallback = None
    for threshold in dict.fromkeys(thresholds):
        grid = ruling_grid.detect_grid(image, threshold)
        if grid is None:
            continue
        if grid.rows == len(matrix) and grid.columns == len(matrix[0]):
            return (grid.left, grid.top, grid.right, grid.bottom), image
        if fallback is None:
            fallback = grid
    if fallback is not None:
        return (fallback.left, fallback.top, fallback.right, fallback.bottom), image
    return None, image


def _add_outside_cells(
    document,
    cells: list[CellText],
    bounds: tuple[float, float, float, float] | None,
    page_width: float,
    *,
    above: bool,
) -> None:
    """表外文本（校名/标题/填表日期等）按原相对位置写成段落，避免整行表丢掉页眉标题。"""
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt

    if not cells:
        return
    selected: list[CellText] = []
    if bounds is not None:
        _, top, _, bottom = bounds
        for cell in cells:
            center_y = (cell.bbox[1] + cell.bbox[3]) / 2
            if (above and center_y < top) or (not above and center_y > bottom):
                selected.append(cell)
    if not selected:
        return
    selected.sort(key=lambda item: (item.bbox[1], item.bbox[0]))
    for index, cell in enumerate(selected):
        paragraph = document.add_paragraph()
        paragraph.paragraph_format.space_before = Pt(1 if index else 2)
        paragraph.paragraph_format.space_after = Pt(1)
        paragraph.paragraph_format.line_spacing = 1.0
        left, top, right, bottom = cell.bbox
        center_x = (left + right) / 2
        if abs(center_x - page_width / 2) <= page_width * 0.12:
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
        elif center_x > page_width * 0.72:
            paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        else:
            paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
        run = paragraph.add_run(cell.text.strip())
        run.bold = above and index == 0
        run.font.size = Pt(12 if above and index == 0 else 9.5)


def _table_font_size(rows: int) -> float:
    if rows > 46:
        return 7.5
    if rows > 36:
        return 8.0
    return 9.0


def _scaled_column_widths(
    columns: int, content_width: int, column_widths: tuple[float, ...]
) -> list[int]:
    """按源图列宽等比例缩放到版心宽；没有几何时退回等宽列。"""
    if column_widths and len(column_widths) == columns and sum(column_widths) > 0:
        total = float(sum(column_widths))
        widths = [max(1, int(content_width * width / total)) for width in column_widths]
        widths[-1] = max(1, int(content_width) - sum(widths[:-1]))
        return widths
    base = max(1, int(content_width / columns))
    widths = [base] * columns
    widths[-1] = max(1, int(content_width) - base * (columns - 1))
    return widths


def _write_table(
    document,
    matrix: list[list[str]],
    merges: tuple[tuple[int, int, int, int], ...],
    content_width,
    column_widths: tuple[float, ...] = (),
    row_heights: tuple[float, ...] = (),
    page_geometry: tuple[float, float, int, int] | None = None,
) -> None:
    """把矩阵写成真正可编辑的 Word 表格：固定页宽、合并区真合并、小字号适配单页。

    传入框线网格检出的 ``column_widths`` / ``row_heights``（源图像素）时按同一比例
    缩放、列宽和行高都跟源表一致，避免统一等分后宽列被压窄、高行被压扁。

    有 ``page_geometry=(页宽 cm, 页高 cm, 图宽 px, 图高 px)`` 时按源页面的物理比例
    换算（并限制不超过版心），不能把小表强行拉到版心宽：下划线表单/评审表封面
    检出的局部小网格只有 181 px 宽，按版心宽反算会把行高放大 6 倍，整页被撑成
    3 页，最终触发页数守护把可编辑 OCR 结果替换成整页图片。
    """
    from docx.enum.table import WD_ALIGN_VERTICAL, WD_ROW_HEIGHT_RULE, WD_TABLE_ALIGNMENT
    from docx.shared import Cm, Pt

    rows, columns = len(matrix), len(matrix[0])
    table = document.add_table(rows=rows, cols=columns)
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    cm_per_px: float | None = None
    if (
        column_widths
        and len(column_widths) == columns
        and sum(column_widths) > 0
        and page_geometry is not None
        and page_geometry[2] > 1
        and page_geometry[3] > 1
    ):
        page_width_cm, page_height_cm, page_width_px, _page_height_px = page_geometry
        content_width_cm = max(page_width_cm - 2 * _MARGIN_CM, 5.0)
        content_height_cm = max(page_height_cm - 2 * _MARGIN_CM, 5.0)
        scale_candidates = [
            page_width_cm / page_width_px,
            content_width_cm / sum(column_widths),
        ]
        if row_heights and len(row_heights) == rows and sum(row_heights) > 0:
            scale_candidates.append(content_height_cm / sum(row_heights))
        cm_per_px = min(scale for scale in scale_candidates if scale > 0)
        target_total = min(int(Cm(sum(column_widths) * cm_per_px)), int(content_width))
        widths = [max(1, int(round(Cm(width * cm_per_px)))) for width in column_widths]
        widths[-1] = max(1, widths[-1] + target_total - sum(widths))
    else:
        widths = _scaled_column_widths(columns, content_width, column_widths)
    _set_table_width(table, sum(widths))
    for column_index, width in enumerate(widths):
        table.columns[column_index].width = width
    for row in table.rows:
        for column_index, cell in enumerate(row.cells):
            _set_cell_width(cell, widths[column_index])
    _set_cell_margins(table)
    for r0, c0, r1, c1 in sorted(
        merges,
        key=lambda item: -((item[2] - item[0] + 1) * (item[3] - item[1] + 1)),
    ):
        if r1 < rows and c1 < columns and (r1 > r0 or c1 > c0):
            merged = table.cell(r0, c0).merge(table.cell(r1, c1))
            # python-docx 合并后要把 tcW 改成跨列宽度之和（tcW 是 Word 实际采用的宽度）。
            _set_cell_width(merged, sum(widths[c0 : c1 + 1]))
    if (
        row_heights
        and len(row_heights) == rows
        and column_widths
        and len(column_widths) == columns
        and sum(column_widths) > 0
    ):
        emu_per_px = (
            float(Cm(cm_per_px))
            if cm_per_px is not None
            else float(content_width) / float(sum(column_widths))
        )
        for row, height in zip(table.rows, row_heights, strict=False):
            row.height = int(round(height * emu_per_px))
            row.height_rule = WD_ROW_HEIGHT_RULE.AT_LEAST
    font_size = _table_font_size(rows)
    for row_index, row in enumerate(matrix):
        for column_index, value in enumerate(row):
            text = value.strip()
            if not text:
                continue
            cell = table.cell(row_index, column_index)
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
            cell.text = text
            for paragraph in cell.paragraphs:
                paragraph.paragraph_format.space_before = Pt(0)
                paragraph.paragraph_format.space_after = Pt(0)
                paragraph.paragraph_format.line_spacing = 1.0
                for run in paragraph.runs:
                    run.font.size = Pt(font_size)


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


@dataclass(frozen=True)
class _ScannedPage:
    """一页扫描件的识别与表格重建结果；页面级并行只交换这些纯数据。"""

    index: int
    page_width_cm: float
    page_height_cm: float
    cells: list[CellText]
    layout: TableLayout
    bounds: tuple[float, float, float, float] | None
    page_dims: tuple[int, int] | None


def _cells_from_boxes(boxes) -> list[CellText]:
    return [
        CellText(normalize_decimal_reads(box.text), box.bbox)
        for box in boxes
        if box.bbox is not None and box.text.strip()
    ]


def _build_scanned_page(
    index: int,
    image: bytes,
    page_width_cm: float,
    page_height_cm: float,
    cells: list[CellText],
    layout: TableLayout,
) -> _ScannedPage:
    bounds = None
    page_dims = None
    if layout.matrix:
        bounds, page_pil = _table_bounds(image, layout.matrix)
        if page_pil is not None:
            page_dims = (page_pil.width, page_pil.height)
    return _ScannedPage(index, page_width_cm, page_height_cm, cells, layout, bounds, page_dims)


class OcrTableDocxFallback:
    """扫描件 → 可编辑 Word（表格感知版）。

    有表格的页写成 Word 表格；没有表格的页写成段落。
    """

    def __init__(self, engine: OcrEngine, zoom: float = TABLE_RENDER_ZOOM) -> None:
        if not has_box_recognition(engine):
            raise ConversionError("当前 OCR 引擎不支持区域级识别，无法重建表格")
        self._engine = engine
        self._zoom = zoom

    def _analyze_image(self, index: int, image: bytes) -> _ScannedPage:
        recognize_boxes = getattr(self._engine, "recognize_image_boxes")  # noqa: B009
        cells = _cells_from_boxes(recognize_boxes(image))
        layout = build_table_layout_with_image(image, cells, self._engine, None, None)
        return _build_scanned_page(index, image, 21.0, 29.7, cells, layout)

    def _analyze_pdf_page(self, source_path, index: int) -> _ScannedPage:
        """单页：渲染 → OCR → 表格重建。纯数据返回，供主线程按页序写 Word。"""
        from convert_tool.domain.exceptions import ConversionError

        pages = open_document(source_path)
        if pages is None:
            raise ConversionError("扫描件源 PDF 无法打开")
        try:
            page = pages[index]
            try:
                page_width_cm, page_height_cm = _page_size_cm(page)
            except Exception:  # 拿不到页面尺寸就按 A4
                page_width_cm, page_height_cm = 21.0, 29.7
            image = render_page_png(page, self._zoom)
            # 纯扫描位图页的干净整页图与普通渲染相同，跳过重复渲染；有矢量层的页
            # 仍按原路径重出干净整页图，避免压缩细线被抹平后合并相邻表格。
            try:
                if has_vector_layer(page):
                    rerender, page_image = make_renderers(page, self._zoom)
                else:
                    rerender, page_image = make_cell_renderer(page, self._zoom), None
            except Exception:  # 单页渲染失败就退回不带重渲
                rerender, page_image = None, None
            recognize_boxes = getattr(self._engine, "recognize_image_boxes")  # noqa: B009
            cells = _cells_from_boxes(recognize_boxes(image))
            layout = build_table_layout_with_image(image, cells, self._engine, rerender, page_image)
        finally:
            try:
                pages.close()
            except Exception:
                pass
        return _build_scanned_page(index, image, page_width_cm, page_height_cm, cells, layout)

    def _write_page(self, document, result: _ScannedPage, index: int) -> None:
        from docx.shared import Cm, Pt

        page_width_cm, page_height_cm = result.page_width_cm, result.page_height_cm
        if index == 0:
            section = document.sections[0]
        else:
            # 每页源 PDF 作为独立节：页面尺寸与方向跟着源页走，且强制从新页开始。
            section = document.add_section()
            if document.paragraphs:
                marker = document.paragraphs[-1].paragraph_format
                marker.space_before = Pt(0)
                marker.space_after = Pt(0)
                marker.line_spacing = Pt(1)
        _configure_section(section, page_width_cm, page_height_cm)
        content_width = Cm(max(page_width_cm - 2 * _MARGIN_CM, 5.0))

        matrix = result.layout.matrix
        if matrix:
            page_width_px = result.page_dims[0] if result.page_dims else 1
            page_height_px = result.page_dims[1] if result.page_dims else 1
            geometry = (
                (page_width_cm, page_height_cm, page_width_px, page_height_px)
                if result.page_dims is not None
                else None
            )
            _add_outside_cells(document, result.cells, result.bounds, page_width_px, above=True)
            _write_table(
                document,
                matrix,
                result.layout.merges,
                content_width,
                result.layout.column_widths,
                result.layout.row_heights,
                page_geometry=geometry,
            )
            _add_outside_cells(document, result.cells, result.bounds, page_width_px, above=False)
            return
        # 单栏普通文本页不是表格：按文本框的垂直顺序写段落，避免整页丢失。
        for cell in sorted(result.cells, key=lambda item: (item.bbox[1], item.bbox[0])):
            paragraph = document.add_paragraph()
            paragraph.paragraph_format.space_before = Pt(1)
            paragraph.paragraph_format.space_after = Pt(1)
            paragraph.paragraph_format.line_spacing = 1.0
            run = paragraph.add_run(cell.text.strip())
            run.font.size = Pt(10.5)

    def convert(self, context: ConversionContext) -> None:
        from docx import Document as DocxDocument
        from docx.shared import Pt

        document = DocxDocument()
        normal = document.styles["Normal"]
        normal.font.size = Pt(9)
        normal.paragraph_format.space_before = Pt(0)
        normal.paragraph_format.space_after = Pt(0)
        normal.paragraph_format.line_spacing = 1.0

        probe = open_document(context.source_path)
        if probe is None:
            images = render_document_images(context, self._zoom)
            context.abort_if_requested()
            for index, image in enumerate(images):
                result = self._analyze_image(index, image)
                context.abort_if_requested()
                self._write_page(document, result, index)
                context.progress((index + 1) * 100 / len(images) if images else 100)
            document.save(str(context.target_path))
            return

        total = probe.page_count
        try:
            probe.close()
        except Exception:
            pass
        context.abort_if_requested()

        if total <= 0:
            document.save(str(context.target_path))
            return

        configured = max(1, int(getattr(self._engine, "_workers", 1) or 1))
        # 页面级流水线：OCR 推理仍由引擎锁串行，但其他页的渲染/框线扫描/表结构重建
        # 可与当前页 OCR 重叠。4 路实测把 15 页切片的非 OCR 空等压到约 3.6s；
        # 再往上加线程（6/8 路）与 4 路持平，反而增加 CPU 争抢。
        workers = min(max(4, configured), total)
        if workers <= 1:
            result = self._analyze_pdf_page(context.source_path, 0)
            context.abort_if_requested()
            self._write_page(document, result, 0)
            context.progress(100)
        else:
            pool = ThreadPoolExecutor(max_workers=workers)
            futures = {
                index: pool.submit(self._analyze_pdf_page, context.source_path, index)
                for index in range(total)
            }
            try:
                for index in range(total):
                    result = futures[index].result()
                    context.abort_if_requested()
                    self._write_page(document, result, index)
                    context.progress((index + 1) * 100 / total)
            except BaseException:
                for future in futures.values():
                    future.cancel()
                pool.shutdown(wait=False, cancel_futures=True)
                raise
            else:
                pool.shutdown(wait=True)
        document.save(str(context.target_path))
