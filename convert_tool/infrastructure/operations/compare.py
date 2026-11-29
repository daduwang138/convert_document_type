"""比较与分析操作：逐页文本差异报告、转换质量评分与复合入口。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

from .params import _int_param, _param

_pymupdf = load_pymupdf


def compare_quality(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """对比原文件与转换结果的质量：页面完整性、文本召回率、逐页渲染相似度。

    params: dpi=渲染倍率（默认 1.0，越大越准但越慢）。
    """
    import io

    from PIL import Image, ImageChops, ImageStat

    if len(sources) != 2:
        raise InvalidOperationInputError("质量对比需要恰好 2 个文件（原文、转换结果）")
    zoom = _int_param(params, "dpi", 1, 1, 3)
    pymupdf = _pymupdf()

    def load(path: Path) -> tuple[list[str], list[bytes]]:
        document = pymupdf.open(str(path))
        try:
            if document.page_count == 0:
                raise InvalidOperationInputError(f"{path.name} 没有可对比的页面")
            matrix = pymupdf.Matrix(zoom, zoom)
            texts = [page.get_text("text") for page in document]
            pixmaps = [
                page.get_pixmap(matrix=matrix, alpha=False).tobytes("png") for page in document
            ]
            return texts, pixmaps
        finally:
            document.close()

    def trigrams(text: str) -> set[str]:
        clean = "".join(text.split())
        if len(clean) < 3:
            return {clean} if clean else set()
        return {clean[index : index + 3] for index in range(len(clean) - 2)}

    def render_similarity(left: bytes, right: bytes) -> float:
        with Image.open(io.BytesIO(left)) as first, Image.open(io.BytesIO(right)) as second:
            base = first.convert("L")
            other = second.convert("L").resize(base.size)
            mean = ImageStat.Stat(ImageChops.difference(base, other)).mean[0]
            return max(0.0, 1.0 - mean / 255.0)

    original_texts, original_pix = load(sources[0])
    result_texts, result_pix = load(sources[1])
    total = max(len(original_texts), len(result_texts))

    original_grams = trigrams("".join(original_texts))
    result_grams = trigrams("".join(result_texts))
    recall = len(original_grams & result_grams) / len(original_grams) if original_grams else 1.0

    rows: list[str] = []
    page_scores: list[float] = []
    empty_pages: list[int] = []
    for index in range(total):
        left_text = original_texts[index] if index < len(original_texts) else ""
        right_text = result_texts[index] if index < len(result_texts) else ""
        page_original = trigrams(left_text)
        page_recall = (
            len(page_original & trigrams(right_text)) / len(page_original) if page_original else 1.0
        )
        if left_text.strip() and not right_text.strip():
            empty_pages.append(index + 1)
        if index < len(original_pix) and index < len(result_pix):
            score = render_similarity(original_pix[index], result_pix[index])
            page_scores.append(score)
            rows.append(f"| {index + 1} | {page_recall:.1%} | {score:.1%} |")
        else:
            rows.append(f"| {index + 1} | {page_recall:.1%} | — |")

    average_render = sum(page_scores) / len(page_scores) if page_scores else 0.0
    missing_chars = sum(result_texts[i].count("\ufffd") for i in range(len(result_texts)))
    report = [
        "# 转换质量报告",
        "",
        f"- 原文：`{sources[0].name}`（{len(original_texts)} 页）",
        f"- 结果：`{sources[1].name}`（{len(result_texts)} 页）",
        "",
        "## 总览",
        "",
        "| 指标 | 数值 | 判定 |",
        "|---|---|---|",
        (
            f"| 页面完整性 | {len(result_texts)} / {len(original_texts)} | "
            f"{'✅ 完整' if len(result_texts) >= len(original_texts) else '⚠️ 缺页'} |"
        ),
        f"| 文本召回率 | {recall:.1%} | {_grade(recall, 0.95, 0.8)} |",
        f"| 平均渲染相似度 | {average_render:.1%} | {_grade(average_render, 0.9, 0.7)} |",
        (
            f"| 疑似丢字（U+FFFD） | {missing_chars} 处 | "
            f"{'✅ 无' if missing_chars == 0 else '⚠️ 字体缺失'} |"
        ),
        (
            f"| 内容丢失页 | {len(empty_pages)} 页 | "
            f"{'✅ 无' if not empty_pages else '⚠️ 第 ' + ', '.join(str(p) for p in empty_pages) + ' 页'}"
        ),
        "",
        "## 逐页指标",
        "",
        "| 页 | 文本召回 | 渲染相似度 |",
        "|---|---|---|",
        *rows,
        "",
        "> 渲染相似度按灰度像素平均差换算（100% = 完全一致）。文字重排但内容正确的文档，"
        "该项会明显低于文本召回率，属正常现象；判断转换是否可用以文本召回率为主。",
    ]
    target.write_text("\n".join(report), encoding="utf-8")


def _grade(value: float, good: float, fair: float) -> str:
    if value >= good:
        return "✅ 优秀"
    if value >= fair:
        return "⚠️ 可接受"
    return "❌ 偏差较大"


def compare_pdf(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """逐页文本比较，生成 Markdown 差异报告。params: context_lines=上下文行数。"""
    import difflib

    if len(sources) != 2:
        raise InvalidOperationInputError("比较 PDF 需要恰好 2 个文件")
    context = _int_param(params, "context_lines", 3, 0, 20)
    pymupdf = _pymupdf()

    def page_texts(path: Path) -> list[str]:
        document = pymupdf.open(str(path))
        try:
            if document.page_count == 0:
                raise InvalidOperationInputError(f"{path.name} 没有可比较的页面")
            return [page.get_text("text") for page in document]
        finally:
            document.close()

    left_pages = page_texts(sources[0])
    right_pages = page_texts(sources[1])
    total = max(len(left_pages), len(right_pages))
    report = [
        "# PDF 比较报告",
        "",
        f"- 文件 A：`{sources[0].name}`（{len(left_pages)} 页）",
        f"- 文件 B：`{sources[1].name}`（{len(right_pages)} 页）",
        f"- 页数差异：{len(right_pages) - len(left_pages):+d}",
        "",
    ]
    changed_pages = 0
    for index in range(total):
        left = left_pages[index].splitlines() if index < len(left_pages) else []
        right = right_pages[index].splitlines() if index < len(right_pages) else []
        if left == right:
            continue
        changed_pages += 1
        diff = difflib.unified_diff(
            left,
            right,
            fromfile=f"A 第 {index + 1} 页",
            tofile=f"B 第 {index + 1} 页",
            lineterm="",
            n=context,
        )
        report.append(f"## 第 {index + 1} 页")
        report.append("")
        report.append("```diff")
        report.extend(diff)
        report.append("```")
        report.append("")
    if changed_pages == 0:
        report.append("两个 PDF 的文本内容完全一致。")
    else:
        report.insert(4, f"- 有差异的页数：{changed_pages} / {total}")
    target.write_text("\n".join(report), encoding="utf-8")


def pdf_compare(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """比较或评分。params: mode=diff|score。"""
    mode = _param(params, "mode", "diff")
    if mode == "diff":
        compare_pdf(sources, target, params)
        return
    if mode == "score":
        compare_quality(sources, target, params)
        return
    raise InvalidOperationInputError("mode 只能是 diff / score")
