"""PDF 矢量层重渲：给表格重建提供「干净整页图」与「逐格高清图」。

扫描件表格的误差有两层，都靠矢量层解决：

1. **切表**：1 px 细线在 JPEG q50 或轻度歪斜下几乎消失，段划分会把相邻两张表并成一张。
   整页按渲染倍率重出一张干净图（``page_image``）只用于扫线，文本块坐标仍取自原渲染图。
2. **认字**：整页位图裁格只能拿到被压缩糊掉的像素。逐格按高倍重出（``rerender``）是干净的
   PDF 字。

两条都要求像素坐标与 PDF 点的倍率关系明确，所以 :func:`make_renderers` 和调用方的
``render_pages(zoom=...)`` 必须用同一个 ``zoom``。
"""

from __future__ import annotations

import io


def make_cell_renderer(page, zoom: float, cell_zoom: float = 6.0):
    """返回逐格重渲函数 ``rerender(bbox)``（高倍矢量/原图裁格认字用）。"""
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    pymupdf = load_pymupdf()
    cell_matrix = pymupdf.Matrix(cell_zoom, cell_zoom)
    scale = 1.0 / zoom if zoom else 1.0

    def rerender(bbox: tuple[float, float, float, float]) -> bytes:
        rect = pymupdf.Rect(bbox[0] * scale, bbox[1] * scale, bbox[2] * scale, bbox[3] * scale)
        rect.normalize()
        return page.get_pixmap(clip=rect, matrix=cell_matrix).tobytes("png")

    return rerender


def render_page_png(page, zoom: float) -> bytes:
    """按渲染倍率出一张整页 PNG（与 ``make_renderers`` 的 page_image 同口径）。"""
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    pymupdf = load_pymupdf()
    return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).tobytes("png")


def has_vector_layer(page) -> bool:
    """页面是否有矢量绘制或文字层；纯扫描位图页的“干净整页图”与普通渲染相同，
    可跳过重复渲染。解析失败按有矢量层处理，保持旧路径。"""
    try:
        if page.get_text().strip():
            return True
        return bool(page.get_drawings())
    except Exception:
        return True


def make_renderers(page, zoom: float, cell_zoom: float = 6.0):
    """返回 ``(rerender, page_image)``；坐标系为 ``zoom`` 倍率下的像素。

    ``rerender(bbox)`` 按 ``cell_zoom`` 出单格图，``page_image`` 是同 ``zoom`` 的整页 PNG。
    两者都返回 PNG 字节，可直接交给 :func:`tables.image_table.build_table_with_image`。
    """
    rerender = make_cell_renderer(page, zoom, cell_zoom)
    page_image = render_page_png(page, zoom)
    return rerender, page_image


def open_document(source_path):
    """打开 PDF 返回 document；不是 PDF 或打不开就返回 ``None``。

    同一份文件只开一次，调用方负责在结束时 ``close()``。
    """
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    path = str(source_path)
    if not path.lower().endswith(".pdf"):
        return None
    try:
        return load_pymupdf().open(path)
    except Exception:  # 打不开 PDF 就走不带重渲的老路
        return None


def png_size(data: bytes) -> tuple[int, int] | None:
    """读 PNG 头里的宽高，用来核对两张图是否同尺寸（不依赖 Pillow）。"""
    if len(data) < 24 or not data.startswith(b"\x89PNG"):
        return None
    try:
        view = io.BytesIO(data)
        header = view.read(24)
        return int.from_bytes(header[16:20], "big"), int.from_bytes(header[20:24], "big")
    except Exception:
        return None
