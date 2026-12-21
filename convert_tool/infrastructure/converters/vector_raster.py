"""矢量图形组（电子发票的监制章）整体栅格化。

电子发票的椭圆监制章是**用剪切路径（clip path）+ 图形组**绘制的：内容不进入
文本层（`get_text()` 提取不到，属防伪设计），但在页面上可见。pdf2docx 用 OpenCV
对**页面位图**做轮廓检测找「SVG 区域」，于是把章切成几十个笔画碎片、逐块渲染
成图片插入 Word——用户在 Word 里看到的就是一堆红色乱码。

修法：转换前把这类图形组**整体渲染成一张位图**再放回原位。位图是连续像素，
轮廓检测面对它只会得到一个外轮廓 → 输出 1 张完整图，章完整保留、无碎片。

两个必须做对的细节（都踩过）：
1. 章图必须**只含矢量、不含文字**——否则章压住的标题（「电子发票（普通发票）」）
   会被烘焙进图片、与文字层重复。做法：先做一份删掉全部文字的副本，在副本上渲染。
2. 原 PDF 里移除矢量必须用 **redaction 且 text=PDF_REDACT_TEXT_NONE**（只删矢量、
   保留文字）。早期实现用白色矩形覆盖，会把压在章下的标题文字一并遮掉——pdf2docx
   会丢弃被图形遮挡的文字行，标题因此被拆成「子发票（普通发票）」。
"""

from __future__ import annotations

import tempfile
import time
from pathlib import Path

from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

# 图形组面积超过页面该比例时视为「整页分组」，不是局部图形
_MAX_GROUP_AREA_RATIO = 0.3
# 小于该边长的图形组是线条残留，不值得栅格化
_MIN_GROUP_SIZE = 4.0
_RENDER_ZOOM = 3.0
# 这一步把局部矢量组整体栅格化：pdf2docx 不再把图形切成几十个笔画碎片，
# 页面位图的轮廓检测也更快。逐组 apply_redactions 在图形密集页上是平方级开销
# （实测一份 34 页论文因此跑了 17 分钟），所以下面按页批量 redact、只 apply 一次。
_MAX_GROUPS_PER_PAGE = 2
_MAX_GROUPS_TOTAL = 3
# 整份文档的时间预算：超时直接放弃栅格化，不让一步后处理拖死整次转换
_TIME_BUDGET_SECONDS = 30.0


def _redact_flags() -> dict:
    """redaction 参数（PDF_REDACT_* 常量在类型存根中缺失，用 getattr 兜底）。"""
    pymupdf = load_pymupdf()
    return {
        "text_none": getattr(pymupdf, "PDF_REDACT_TEXT_NONE", 0),
        "text_remove": getattr(pymupdf, "PDF_REDACT_TEXT_REMOVE", 1),
        "image_none": getattr(pymupdf, "PDF_REDACT_IMAGE_NONE", 0),
        "line_art_none": getattr(pymupdf, "PDF_REDACT_LINE_ART_NONE", 0),
        "line_art_remove": getattr(pymupdf, "PDF_REDACT_LINE_ART_REMOVE_IF_COVERED", 1),
    }


def _group_rects(page) -> list:
    """页面内的局部矢量图形组（排除整页分组与线条）。"""
    try:
        drawings = page.get_drawings(extended=True)
    except TypeError:  # pragma: no cover - 旧版 PyMuPDF 无 extended
        return []
    page_area = abs(page.rect.width * page.rect.height)
    if page_area <= 0:
        return []
    rects = []
    for item in drawings:
        if item.get("type") != "group":
            continue
        rect = item.get("rect")
        if rect is None:
            continue
        if rect.width < _MIN_GROUP_SIZE or rect.height < _MIN_GROUP_SIZE:
            continue
        if abs(rect.width * rect.height) > page_area * _MAX_GROUP_AREA_RATIO:
            continue
        rects.append(rect)
    return rects


def _render_without_text(source_pdf: Path, folder: Path, pages: set[int] | None = None):
    """生成一份删除文字（只处理有图形组的页）的副本，用于渲染「纯矢量」位图。"""
    pymupdf = load_pymupdf()
    flags = _redact_flags()
    document = pymupdf.open(str(source_pdf))
    try:
        for page_index in range(document.page_count):
            if pages is not None and page_index not in pages:
                continue
            page = document[page_index]
            page.add_redact_annot(page.rect)
            page.apply_redactions(
                text=flags["text_remove"],
                graphics=flags["line_art_none"],
                images=flags["image_none"],
            )
        return document
    except Exception:  # pragma: no cover - 渲染副本失败时退回原页
        document.close()
        return None


def rasterize_vector_groups(source_pdf: Path, *, output_dir: Path | None = None) -> Path | None:
    """把矢量图形组整体栅格化，返回新 PDF 路径；无需处理时返回 None。

    结果写到 ``output_dir``（由调用方负责清理）；未指定时落临时目录，调用方需自行删除。
    """
    pymupdf = load_pymupdf()
    flags = _redact_flags()

    probe = pymupdf.open(str(source_pdf))
    try:
        rects_by_page = [_group_rects(probe[page_index]) for page_index in range(probe.page_count)]
    finally:
        probe.close()
    if not any(rects_by_page):
        return None
    total_groups = sum(len(rects) for rects in rects_by_page)
    if total_groups > _MAX_GROUPS_TOTAL or any(
        len(rects) > _MAX_GROUPS_PER_PAGE for rects in rects_by_page
    ):
        # 矢量组太密集，不是发票监制章这种局部图形，跳过以免 apply_redactions 卡死。
        return None

    deadline = time.monotonic() + _TIME_BUDGET_SECONDS
    group_pages = {index for index, rects in enumerate(rects_by_page) if rects}
    with tempfile.TemporaryDirectory(prefix="raster-vec-") as folder:
        root = Path(folder)
        # 1) 在「无文字」副本上渲染图形组，得到只含矢量的位图。
        #    只对真有图形组的页去文字：全文档 apply_redactions 在密集页上极慢。
        clean = _render_without_text(source_pdf, root, group_pages)
        if time.monotonic() > deadline:
            if clean is not None:
                clean.close()
            return None
        images: dict[tuple[int, int], Path] = {}
        try:
            for page_index, rects in enumerate(rects_by_page):
                if time.monotonic() > deadline:
                    return None
                for order, rect in enumerate(rects):
                    if clean is None:
                        continue
                    pixmap = clean[page_index].get_pixmap(
                        matrix=pymupdf.Matrix(_RENDER_ZOOM, _RENDER_ZOOM), clip=rect
                    )
                    if pixmap.width < 2 or pixmap.height < 2:
                        continue
                    image = root / f"group_{page_index}_{order}.png"
                    pixmap.save(str(image))
                    images[(page_index, order)] = image
        finally:
            if clean is not None:
                clean.close()
        if not images:
            return None

        # 2) 原文档：只移除矢量（保留文字），再贴回位图。
        #    每页的 redact 注释先全部加上、最后只 apply 一次：逐组 apply 在
        #    图形密集页上是平方级开销。
        document = pymupdf.open(str(source_pdf))
        try:
            for page_index, rects in enumerate(rects_by_page):
                if time.monotonic() > deadline:
                    # 已超时间预算：放弃栅格化，退回 pdf2docx 常规处理。
                    return None
                page = document[page_index]
                pending: list[tuple] = []
                for order, rect in enumerate(rects):
                    image_path = images.get((page_index, order))
                    if image_path is None:
                        continue
                    page.add_redact_annot(rect)
                    pending.append((rect, image_path))
                if not pending:
                    continue
                page.apply_redactions(
                    text=flags["text_none"],
                    graphics=flags["line_art_remove"],
                    images=flags["image_none"],
                )
                for rect, image_path in pending:
                    page.insert_image(rect, filename=str(image_path))
            output = root / "rasterized.pdf"
            document.save(str(output))
            saved = output.read_bytes()
        finally:
            document.close()

    target = (output_dir or Path(tempfile.mkdtemp(prefix="raster-vec-out-"))) / "rasterized.pdf"
    target.write_bytes(saved)
    return target
