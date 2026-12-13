"""判定 PDF 的文本层是否「真的能用」：图片为主 + 零星几个字不算文本层。

扫描站/政务站导出的证件、票证常常带一个极稀薄的文本层：整页是照片，只多出
「样图：」或「车辆行驶证（样本） 1」十几个字。按「任意一页有非空文本即算文本层」
的老规则，这类文件会走坐标重建，结果 Word 里只剩那十几个字和原图，证件正文
根本没有被 OCR——用户看到的就是「转换成功但内容全丢」。

判定两条同时成立才降级为扫描件：

* 全文实义字符低于 ``max(50, 20 × 页数)``；
* 图片覆盖面积占页面比例平均高于 30%。

空白矢量表单（有表格线、没图、只有标题）两条不同时成立，仍按文本层处理，
不会被 OCR 把表格结构冲掉。
"""

from __future__ import annotations

from pathlib import Path

from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

# 全文实义字符下限（含随页数放大的分量）。
MIN_TOTAL_CHARS = 50
MIN_CHARS_PER_PAGE = 20
# 图片平均覆盖率下限：低于此值认为版面主体仍是文字/矢量线。
MIN_IMAGE_COVERAGE = 0.30


def informative_chars(text: str) -> int:
    """去掉空白后的字符数（空白与换行不算信息量）。"""
    return sum(1 for char in text if not char.isspace())


def page_image_coverage(page) -> float:
    """单页内图片（含被裁切的）覆盖面积占页面比例，0–1。"""
    rect = page.rect
    area = abs(rect.width * rect.height)
    if area <= 0:
        return 0.0
    pymupdf = load_pymupdf()
    covered = 0.0
    for info in page.get_image_info():
        clip = pymupdf.Rect(info["bbox"]) & rect
        if clip.is_empty:
            continue
        covered += abs(clip.width * clip.height)
    return min(covered / area, 1.0)


def has_usable_text_layer(path: Path) -> bool:
    """PDF 是否能用文本层还原版面（False 表示应按扫描件走 OCR）。"""
    pymupdf = load_pymupdf()
    document = pymupdf.open(str(path))
    try:
        pages = document.page_count
        if pages == 0:
            return False
        chars = 0
        coverage = 0.0
        for page in document:
            chars += informative_chars(page.get_text("text"))
            coverage += page_image_coverage(page)
        if chars == 0:
            return False  # 一个字都没有：无文本层，按扫描件处理
        if chars >= max(MIN_TOTAL_CHARS, MIN_CHARS_PER_PAGE * pages):
            return True
        return coverage / pages < MIN_IMAGE_COVERAGE
    finally:
        document.close()
