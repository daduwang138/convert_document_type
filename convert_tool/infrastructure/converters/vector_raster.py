"""矢量图形组（电子发票的监制章）整体栅格化。

电子发票的椭圆监制章是**用剪切路径 + 图形组绘制**的：内容不进入文本层
（`get_text()` 提取不到，属防伪设计），但在页面上可见。pdf2docx 用 OpenCV
对**页面位图**做轮廓检测找「SVG 区域」，于是把章切成几十个笔画碎片、逐块
渲染成图片插入 Word——用户在 Word 里看到的就是一堆红色乱码。

修法：转换前把这类图形组**整体渲染成一张位图**再放回原位。位图是连续像素，
轮廓检测面对它只会得到一个外轮廓 → 输出 1 张完整图，章完整保留、无碎片。

代价（如实记录）：图形组区域内的文字会被烘焙进图片、不可编辑。电子发票的
监制章压在标题上，烘焙后视觉与原件一致；标题文字因此不再是可编辑文本。
"""

from __future__ import annotations

import tempfile
from pathlib import Path

# 图形组面积超过页面该比例时视为「整页分组」，不是局部图形
_MAX_GROUP_AREA_RATIO = 0.3
# 小于该边长的图形组是线条残留，不值得栅格化
_MIN_GROUP_SIZE = 4.0
_RENDER_ZOOM = 3.0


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


def rasterize_vector_groups(source_pdf: Path) -> Path | None:
    """把矢量图形组整体栅格化，返回新 PDF 路径；无需处理时返回 None。"""
    import pymupdf

    document = pymupdf.open(str(source_pdf))
    try:
        total = 0
        with tempfile.TemporaryDirectory(prefix="raster-vec-") as folder:
            root = Path(folder)
            for page_index in range(document.page_count):
                page = document[page_index]
                for order, rect in enumerate(_group_rects(page)):
                    pixmap = page.get_pixmap(matrix=pymupdf.Matrix(_RENDER_ZOOM, _RENDER_ZOOM), clip=rect)
                    if pixmap.width < 2 or pixmap.height < 2:
                        continue
                    image = root / f"group_{page_index}_{order}.png"
                    pixmap.save(str(image))
                    # 先擦白原区域（矢量与叠压其上的文字），再贴回位图：
                    # 贴回后视觉与原件一致，文字不会重复出现。
                    page.draw_rect(rect, color=None, fill=(1, 1, 1))
                    page.insert_image(rect, filename=str(image))
                    total += 1
            if not total:
                return None
            output = root / "rasterized.pdf"
            document.save(str(output))
            saved = output.read_bytes()
    finally:
        document.close()

    target = Path(tempfile.mkdtemp(prefix="raster-vec-out-")) / "rasterized.pdf"
    target.write_bytes(saved)
    return target
