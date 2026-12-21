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

from .source_cache import SourceTextCache, active_cache_for

# 全文实义字符下限（含随页数放大的分量）。
MIN_TOTAL_CHARS = 50
MIN_CHARS_PER_PAGE = 20
# 图片平均覆盖率下限：低于此值认为版面主体仍是文字/矢量线。
MIN_IMAGE_COVERAGE = 0.30
# 乱码文本层：私用区字符占比超过该值即认为字体映射坏了（正常文档 0%–0.3%）。
MAX_PRIVATE_USE_RATIO = 0.02
GARBLED_MIN_CHARS = 200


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


def private_use_ratio(text: str) -> float:
    """私用区字符（U+E000–U+F8FF）占实义字符的比例，字体映射坏掉的直接信号。"""
    total = informative_chars(text)
    if total == 0:
        return 0.0
    private_use = sum(1 for char in text if "\ue000" <= char <= "\uf8ff")
    return private_use / total


def is_garbled_text(text: str) -> bool:
    """文本层是否因字体映射损坏而不可信（抽出来是私用区字符/康熙部首）。"""
    return (
        informative_chars(text) >= GARBLED_MIN_CHARS
        and private_use_ratio(text) > MAX_PRIVATE_USE_RATIO
    )


def has_usable_text_layer(path: Path, *, cache: SourceTextCache | None = None) -> bool:
    """PDF 是否能用文本层还原版面（False 表示应按扫描件走 OCR）。

    两条否定判定：

    * 稀薄文本层（整页照片 + 十几个字）；
    * **乱码文本层**：字体子集缺 ToUnicode 时，抽出来的是私用区字符与康熙部首
      （`\\ue011`、`犠犛／犜`），转成 Word 就是满篇乱码。实测卫生行业标准
      （WS/T 500 系列）私用区占比 3.9%–5.3%，正常中文文档是 0%–0.3%，按 2% 切分。

    显式传入 ``cache``，或当前线程已针对该路径启用缓存时，复用已打开的文档与
    已解析的文本，避免同一次转换里重复打开并整份重抽文本。
    """
    resolved = cache if cache is not None else active_cache_for(path)
    if resolved is not None:
        return _has_usable_text_layer_cached(resolved)
    pymupdf = load_pymupdf()
    document = pymupdf.open(str(path))
    try:
        pages = document.page_count
        if pages == 0:
            return False
        text = "".join(page.get_text("text") for page in document)
        chars = informative_chars(text)
        coverage = sum(page_image_coverage(page) for page in document)
        return judge_text_layer(text, chars, coverage, pages)
    finally:
        document.close()


def _has_usable_text_layer_cached(cache: SourceTextCache) -> bool:
    pages = cache.page_count
    if pages == 0:
        return False
    text = cache.full_text()
    chars = informative_chars(text)
    document = cache.document
    coverage = sum(page_image_coverage(document[index]) for index in range(pages))
    return judge_text_layer(text, chars, coverage, pages)


def judge_text_layer(text: str, chars: int, coverage: float, pages: int) -> bool:
    """按实义字符数、乱码比例与图片覆盖率给出文本层是否可用的结论。

    拆出来是为了让「已经抽好文本」的调用方（如 PDF→TXT）直接复用判定，
    不必为判定再重开文档、重抽一遍全文。
    """
    if chars == 0:
        return False  # 一个字都没有：无文本层，按扫描件处理
    if is_garbled_text(text):
        return False  # 字体映射坏掉：文本层不可信，交给 OCR
    if chars >= max(MIN_TOTAL_CHARS, MIN_CHARS_PER_PAGE * pages):
        return True
    return coverage / pages < MIN_IMAGE_COVERAGE
