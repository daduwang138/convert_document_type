"""图片密集页的「聚块栅格化」。

有论文/海报类 PDF 的插图是从 PPT 或 AI 拼进来的：一页里挂着上千个图片 XObject
（实测 arXiv 图册论文第 5 页 2850 个），pdf2docx 会逐个抽取、裁剪、重新编码，
单页跑十几分钟。用户看到的现象是「50 页 PDF 转了 12 分钟」。

修法：转换前把这类页上位置相邻的图片聚成若干块，每块整块渲染成一张位图，再把
原图从页面里 redact 掉、贴回这块位图。页面视觉不变，但 XObject 数量从上千降到个位数，
pdf2docx 的逐图开销随之消失（实测同一页 10 分钟以上 → 20 秒）。

代价：聚块内原本的细小文字（图内标注）会被烘焙进位图，不再是可编辑文本；
正文、图注在聚块之外，仍走正常文本流。
"""

from __future__ import annotations

import tempfile
import time
from pathlib import Path

from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

# 一页图片 XObject 超过该数量才值得聚块；普通图文页（几十张）不必处理
_MIN_IMAGES_PER_PAGE = 200
# 聚块时允许把相邻图片并进来的间隙（pt）
_CLUSTER_GAP = 6.0
# 小于该面积的聚块（线条、项目符号图标）没价值
_MIN_CLUSTER_AREA = 400.0
# 位图分辨率：图内文字要能看清，200 dpi 是印刷可读的下限
_DPI = 200
# 整份文档的时间预算：聚块本身不该拖慢转换
_TIME_BUDGET_SECONDS = 60.0


def _redact_flags() -> dict:
    pymupdf = load_pymupdf()
    return {
        "text_remove": getattr(pymupdf, "PDF_REDACT_TEXT_REMOVE", 1),
        "image_remove": getattr(pymupdf, "PDF_REDACT_IMAGE_REMOVE", 1),
        "line_art_remove": getattr(pymupdf, "PDF_REDACT_LINE_ART_REMOVE_IF_TOUCHED", 2),
    }


def _cluster_rects(rects: list) -> list:
    """把相交或邻近（间距 ≤ `_CLUSTER_GAP`）的矩形合并成块，直到稳定。

    注意：PyMuPDF 的 `Rect` 不支持就地 `|=`（会只改局部名字、列表里的矩形不变），
    必须用 `include_rect()`。
    """
    clusters = [type(rect)(rect) for rect in rects]
    changed = True
    while changed:
        changed = False
        merged: list = []
        for rect in clusters:
            grown = rect + (-_CLUSTER_GAP, -_CLUSTER_GAP, _CLUSTER_GAP, _CLUSTER_GAP)
            for target in merged:
                if target.intersects(grown):
                    target.include_rect(rect)
                    changed = True
                    break
            else:
                merged.append(rect)
        clusters = merged
    return [rect for rect in clusters if abs(rect.width * rect.height) >= _MIN_CLUSTER_AREA]


def _dense_pages(document) -> list[int]:
    return [
        index
        for index in range(document.page_count)
        if len(document[index].get_images(full=True)) >= _MIN_IMAGES_PER_PAGE
    ]


def flatten_images(
    source_pdf: Path, min_images: int | None = None, *, output_dir: Path | None = None
) -> Path | None:
    """把图片密集页聚块栅格化，返回新 PDF 路径；无需处理时返回 None。

    结果写到 ``output_dir``（由调用方负责清理）；未指定时落临时目录，调用方需自行删除。
    """
    pymupdf = load_pymupdf()
    flags = _redact_flags()
    threshold = _MIN_IMAGES_PER_PAGE if min_images is None else min_images

    probe = pymupdf.open(str(source_pdf))
    try:
        pages = [
            index
            for index in range(probe.page_count)
            if len(probe[index].get_images(full=True)) >= threshold
        ]
        if not pages:
            return None
        clusters_by_page: dict[int, list] = {}
        for page_index in pages:
            page = probe[page_index]
            rects = [pymupdf.Rect(info["bbox"]) for info in page.get_image_info(xrefs=True)]
            clusters = _cluster_rects(rects) if rects else [pymupdf.Rect(page.rect)]
            if clusters:
                clusters_by_page[page_index] = clusters
    finally:
        probe.close()
    if not clusters_by_page:
        return None

    deadline = time.monotonic() + _TIME_BUDGET_SECONDS
    with tempfile.TemporaryDirectory(prefix="flatten-img-") as folder:
        root = Path(folder)
        document = pymupdf.open(str(source_pdf))
        try:
            for page_index, clusters in clusters_by_page.items():
                if time.monotonic() > deadline:
                    # 超预算：前面已处理的页保持，剩余按原样交给 pdf2docx
                    break
                page = document[page_index]
                pending: list[tuple] = []
                for order, clip in enumerate(clusters):
                    pixmap = page.get_pixmap(clip=clip, dpi=_DPI)
                    if pixmap.width < 2 or pixmap.height < 2:
                        continue
                    image_path = root / f"cluster_{page_index}_{order}.png"
                    pixmap.save(str(image_path))
                    page.add_redact_annot(clip)
                    pending.append((clip, image_path))
                if not pending:
                    continue
                page.apply_redactions(
                    images=flags["image_remove"],
                    graphics=flags["line_art_remove"],
                    text=flags["text_remove"],
                )
                for clip, image_path in pending:
                    page.insert_image(clip, filename=str(image_path))
            output = root / "flattened.pdf"
            document.save(str(output))
            saved = output.read_bytes()
        finally:
            document.close()

    target = (output_dir or Path(tempfile.mkdtemp(prefix="flatten-img-out-"))) / "flattened.pdf"
    target.write_bytes(saved)
    return target
