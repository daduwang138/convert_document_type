"""比较与分析操作：逐页文本差异报告、转换质量评分与复合入口。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from statistics import median

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

from .params import CompareParams

_pymupdf = load_pymupdf


def compare_quality(sources: Sequence[Path], target: Path, opts: CompareParams) -> None:
    """对比原文件与转换结果的质量：页面完整性、文本召回率、逐页渲染相似度。

    dpi=渲染倍率（默认 1.0，越大越准但越慢）。按页渲染并即时比对，内存峰值只与
    单页位图相关，不在内存中同时保留两整份文档的全部页面图像。
    """
    from PIL import Image, ImageChops, ImageStat

    if len(sources) != 2:
        raise InvalidOperationInputError("质量对比需要恰好 2 个文件（原文、转换结果）")
    zoom = opts.dpi
    pymupdf = _pymupdf()
    matrix = pymupdf.Matrix(zoom, zoom)

    def open_document(path: Path):
        document = pymupdf.open(str(path))
        if document.page_count == 0:
            document.close()
            raise InvalidOperationInputError(f"{path.name} 没有可对比的页面")
        return document

    def page_image(document, index: int):
        pixmap = document[index].get_pixmap(matrix=matrix, alpha=False)
        return Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)

    def trigrams(text: str) -> set[str]:
        clean = "".join(text.split())
        if len(clean) < 3:
            return {clean} if clean else set()
        return {clean[index : index + 3] for index in range(len(clean) - 2)}

    def render_similarity(first, second) -> float:
        base = first.convert("L")
        other = second.convert("L").resize(base.size)
        mean = ImageStat.Stat(ImageChops.difference(base, other)).mean[0]
        return max(0.0, 1.0 - mean / 255.0)

    original = open_document(sources[0])
    try:
        result = open_document(sources[1])
        try:
            original_texts = [page.get_text("text") for page in original]
            result_texts = [page.get_text("text") for page in result]
            total = max(len(original_texts), len(result_texts))

            original_grams = trigrams("".join(original_texts))
            result_grams = trigrams("".join(result_texts))
            recall = (
                len(original_grams & result_grams) / len(original_grams) if original_grams else 1.0
            )

            rows: list[str] = []
            page_scores: list[float] = []
            empty_pages: list[int] = []
            for index in range(total):
                left_text = original_texts[index] if index < len(original_texts) else ""
                right_text = result_texts[index] if index < len(result_texts) else ""
                page_original = trigrams(left_text)
                page_recall = (
                    len(page_original & trigrams(right_text)) / len(page_original)
                    if page_original
                    else 1.0
                )
                if left_text.strip() and not right_text.strip():
                    empty_pages.append(index + 1)
                if index < original.page_count and index < result.page_count:
                    score = render_similarity(
                        page_image(original, index), page_image(result, index)
                    )
                    page_scores.append(score)
                    rows.append(f"| {index + 1} | {page_recall:.1%} | {score:.1%} |")
                else:
                    rows.append(f"| {index + 1} | {page_recall:.1%} | — |")
        finally:
            result.close()
    finally:
        original.close()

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


def compare_pdf(sources: Sequence[Path], target: Path, opts: CompareParams) -> None:
    """逐页文本比较，生成 Markdown 差异报告。context_lines=上下文行数。"""
    import difflib

    if len(sources) != 2:
        raise InvalidOperationInputError("比较 PDF 需要恰好 2 个文件")
    context = opts.context_lines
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


def _collect_lines(document) -> list[tuple[int, str, float, float, float, float]]:
    """逐行收集（页码, 文本, 字号, y0, y1, 页高）。"""
    lines: list[tuple[int, str, float, float, float, float]] = []
    for page_index, page in enumerate(document):
        height = page.rect.height
        data = page.get_text("dict")
        for block in data.get("blocks", []):
            for line in block.get("lines", []):
                spans = [
                    span for span in line.get("spans", []) if str(span.get("text", "")).strip()
                ]
                if not spans:
                    continue
                text = "".join(str(span["text"]) for span in spans).strip()
                size = max(float(span["size"]) for span in spans)
                bbox = line["bbox"]
                lines.append((page_index, text, size, bbox[1], bbox[3], height))
    return lines


def generate_outline(
    sources: Sequence[Path], target: Path, params: Mapping[str, str] | None = None
) -> None:
    """从文本层提取标题层级，生成带页码的 Markdown 大纲。

    层级按字号聚类：字号越大级别越高，最多三级。排除页眉页脚带内的小字号文本，
    避免运行页眉被当成标题。
    """
    pymupdf = _pymupdf()
    document = pymupdf.open(str(sources[0]))
    try:
        if document.page_count == 0:
            raise InvalidOperationInputError("PDF 没有可解析的页面")
        lines = _collect_lines(document)
    finally:
        document.close()
    if not lines:
        raise InvalidOperationInputError("PDF 没有文本层，无法生成大纲（扫描件请先 OCR）")

    body = median(size for _, _, size, *_ in lines)
    headings: list[tuple[int, str, float]] = []
    for page_index, text, size, y0, y1, height in lines:
        if size < body * 1.05:
            continue
        in_band = y1 < height * 0.08 or y0 > height * 0.92
        if in_band and size < body * 1.2:
            continue
        if len(text) > 80 or text.endswith(("。", ".", "；", ";", "，", ",")):
            continue
        headings.append((page_index, text, size))
    if not headings:
        raise InvalidOperationInputError("未识别到标题层级（文档可能没有明显的标题字号差异）")

    ordered = sorted({size for _, _, size in headings}, reverse=True)
    levels = {size: min(index + 1, 3) for index, size in enumerate(ordered)}
    lines_out = ["# 文档大纲", ""]
    for page_index, text, size in headings:
        lines_out.append(f"{'#' * levels[size]} {text}（第 {page_index + 1} 页）")
    target.write_text("\n".join(lines_out) + "\n", encoding="utf-8")


def pdf_compare(sources: Sequence[Path], target: Path, params: Mapping[str, str]) -> None:
    """比较或评分。params: mode=diff|score。"""
    opts = CompareParams.from_mapping(params)
    if opts.mode == "diff":
        compare_pdf(sources, target, opts)
        return
    if opts.mode == "score":
        compare_quality(sources, target, opts)
        return
    raise InvalidOperationInputError("mode 只能是 diff / score")
