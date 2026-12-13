"""扫描件 OCR 精度评测（CER / 字符准确率），真值来自公开 PDF 自带的文本层。

思路：公开样本本来就有文本层（可当人工级真值），把它渲染成图片、按几种真实拍摄/
扫描条件劣化，再让 OCR 引擎识别，用编辑距离算 CER。这样既能量化「扫描件精度」，
又不用收任何含隐私的样本。

条件（对应真实来源）：

| 条件 | 模拟的真实场景 |
|---|---|
| clean-200 | 标准扫描仪 200 dpi |
| clean-150 | 低清扫描、传真件 |
| jpeg-50 | 微信/QQ 转发后的重压缩 |
| rotate-0.7 | 手机拍照没端平 |
| noise-low | 手机在弱光下拍摄（噪点 + 轻微模糊） |

用法：

    py -3.12 -m tools.eval_ocr_cer --only 公开- --docs 3 --pages 6 \
        --output docs/baselines/ocr_cer.json --markdown docs/baselines/ocr_cer.md
"""

from __future__ import annotations

import argparse
import io
import json
import tempfile
import time
from collections import Counter
from pathlib import Path

SAMPLE_DIR = Path("tests/测试文件")

CONDITIONS = ("clean-200", "clean-150", "jpeg-50", "rotate-0.7", "noise-low")


def informative(text: str) -> str:
    return "".join(char for char in text if not char.isspace())


def edit_distance(first: str, second: str) -> int:
    """Levenshtein 距离（滚动一维数组，时间 O(nm)、空间 O(m)）。"""
    if first == second:
        return 0
    if not first:
        return len(second)
    if not second:
        return len(first)
    previous = list(range(len(second) + 1))
    for row_index, first_char in enumerate(first, start=1):
        current = [row_index] + [0] * len(second)
        for column_index, second_char in enumerate(second, start=1):
            cost = 0 if first_char == second_char else 1
            current[column_index] = min(
                previous[column_index] + 1,
                current[column_index - 1] + 1,
                previous[column_index - 1] + cost,
            )
        previous = current
    return previous[-1]


def line_cer(hypothesis_lines: list[str], truth_lines: list[str]) -> tuple[float, float]:
    """行级 CER：逐行找最佳对应行后算编辑距离，缺行按全长计错。

    为什么不做整页编辑距离：PDF 文本层按内容流给出顺序，OCR 按几何位置给出顺序，
    表格与多栏文档上两者天然不同，整页编辑距离会把「顺序不同」算成「认错字」，
    实测能把 98% 的字符召回压成 0.97 的 CER。行级对照只回答「这一行认对没有」。
    """
    truth_lines = [informative(line) for line in truth_lines]
    truth_lines = [line for line in truth_lines if len(line) >= 2]
    candidates = [informative(line) for line in hypothesis_lines]
    candidates = [line for line in candidates if line]
    if not truth_lines:
        return 0.0, 1.0

    used: set[int] = set()
    total_distance = 0
    total_chars = 0
    matched = 0
    for truth in truth_lines:
        total_chars += len(truth)
        truth_set = set(truth)
        best_index = -1
        best_score = 0.0
        for index, candidate in enumerate(candidates):
            if index in used:
                continue
            if abs(len(candidate) - len(truth)) > max(3, int(len(truth) * 0.35)):
                continue
            overlap = len(truth_set & set(candidate))
            score = overlap / max(len(truth_set | set(candidate)), 1)
            if score > best_score:
                best_score = score
                best_index = index
        if best_index < 0 or best_score < 0.30:
            total_distance += len(truth)
            continue
        used.add(best_index)
        matched += 1
        total_distance += edit_distance(candidates[best_index], truth)
    return total_distance / total_chars, matched / len(truth_lines)


def char_overlap(hypothesis: str, truth: str) -> tuple[float, float]:
    """顺序无关的字符召回/精确率（多重集交集）。

    双栏论文这类版面，OCR 的阅读顺序和文本层顺序天然不同，编辑距离会把「顺序不同」
    算成错字；召回率只回答「字有没有认出来」，两者一起看才不误导。
    """
    truth_counter = Counter(truth)
    hypothesis_counter = Counter(hypothesis)
    common = sum((truth_counter & hypothesis_counter).values())
    recall = common / len(truth) if truth else 0.0
    precision = common / len(hypothesis) if hypothesis else 0.0
    return recall, precision


def degrade(page_bytes: bytes, condition: str):
    """把页面 PNG 变成「被劣化过的扫描件」。"""
    import numpy as np
    from PIL import Image, ImageFilter

    image = Image.open(io.BytesIO(page_bytes)).convert("RGB")
    if condition == "clean-200":
        return image
    if condition == "clean-150":
        width, height = image.size
        small = image.resize((int(width * 0.75), int(height * 0.75)), Image.LANCZOS)
        return small
    if condition == "jpeg-50":
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=50)
        buffer.seek(0)
        return Image.open(buffer).convert("RGB")
    if condition == "rotate-0.7":
        return image.rotate(0.7, resample=Image.BICUBIC, expand=True, fillcolor=(255, 255, 255))
    if condition == "noise-low":
        blurred = image.filter(ImageFilter.GaussianBlur(radius=0.6))
        array = np.asarray(blurred).astype("int16")
        rng = np.random.default_rng(seed=20261214)
        noise = rng.normal(0, 9, array.shape).astype("int16")
        noisy = np.clip(array + noise, 0, 255).astype("uint8")
        return Image.fromarray(noisy)
    raise ValueError(f"未知条件 {condition}")


def render_pages(path: Path, limit: int, dpi: int = 200) -> list[tuple[bytes, list[str]]]:
    """渲染前 limit 页，返回 (PNG 字节, 文本层真值的行列表)。"""
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    pymupdf = load_pymupdf()
    document = pymupdf.open(str(path))
    try:
        pages = []
        for index, page in enumerate(document):
            if index >= limit:
                break
            truth_lines = page.get_text("text").splitlines()
            if len(informative("".join(truth_lines))) < 80:  # 封面/插图页没有可比内容
                continue
            pages.append((page.get_pixmap(dpi=dpi).tobytes("png"), truth_lines))
        return pages
    finally:
        document.close()


def ocr_lines(engine, storage, image) -> list[str]:
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    document = storage.store_upload("page.png", io.BytesIO(buffer.getvalue()))
    try:
        pages = engine.recognize(document)
        lines = []
        for ocr_page in pages:
            lines.extend(line.text for line in getattr(ocr_page, "boxes", ()) or ())
            if not getattr(ocr_page, "boxes", None):
                lines.extend(ocr_page.lines)
        return lines
    finally:
        storage.discard(document)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=SAMPLE_DIR)
    parser.add_argument("--only", default="公开-", help="文件名子串过滤")
    parser.add_argument("--docs", type=int, default=3, help="取几份文档")
    parser.add_argument("--pages", type=int, default=6, help="每份取几页")
    parser.add_argument("--conditions", default=",".join(CONDITIONS))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--markdown", type=Path)
    args = parser.parse_args()

    from convert_tool.infrastructure.ocr.factory import build_runtime_ocr_engine
    from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage

    conditions = [item.strip() for item in args.conditions.split(",") if item.strip()]
    storage = LocalFileStorage(Path(tempfile.mkdtemp(prefix="cer_storage_")))
    engine = build_runtime_ocr_engine(None, storage, 2.0)
    status = getattr(engine, "status", None)
    if status is not None and not status.available:
        print(f"OCR 不可用：{status.reason}")
        return 1
    print(f"OCR 引擎：{getattr(status, 'engine', 'runtime')}", flush=True)

    documents = sorted(args.dir.glob("*.pdf"))
    if args.only:
        documents = [path for path in documents if args.only in path.name]

    from convert_tool.infrastructure.converters.text_layer import has_usable_text_layer

    rows: list[dict] = []
    used_docs = 0
    for source in documents:
        if used_docs >= args.docs:
            break
        if not has_usable_text_layer(source):
            continue
        pages = render_pages(source, args.pages)
        if not pages:
            continue
        used_docs += 1
        for condition in conditions:
            started = time.perf_counter()
            total_distance = 0
            total_truth = 0
            total_recall_numerator = 0
            total_precision_numerator = 0
            total_hypothesis = 0
            total_lines = 0
            matched_lines = 0
            for page_bytes, truth_lines in pages:
                image = degrade(page_bytes, condition)
                hypothesis_lines = ocr_lines(engine, storage, image)
                page_cer, page_match = line_cer(hypothesis_lines, truth_lines)
                truth = informative("".join(truth_lines))
                hypothesis = informative("".join(hypothesis_lines))
                total_distance += page_cer * len(truth)
                total_truth += len(truth)
                total_hypothesis += len(hypothesis)
                total_lines += 1
                matched_lines += page_match
                common = sum((Counter(truth) & Counter(hypothesis)).values())
                total_recall_numerator += common
                total_precision_numerator += common
            row = {
                "sample": source.name,
                "condition": condition,
                "pages": len(pages),
                "truth_chars": total_truth,
                "cer": round(total_distance / total_truth, 4) if total_truth else None,
                "char_accuracy": round(1 - total_distance / total_truth, 4)
                if total_truth
                else None,
                "line_match": round(matched_lines / total_lines, 4) if total_lines else None,
                "char_recall": round(total_recall_numerator / total_truth, 4)
                if total_truth
                else None,
                "char_precision": round(total_precision_numerator / total_hypothesis, 4)
                if total_hypothesis
                else None,
                "seconds": round(time.perf_counter() - started, 1),
            }
            rows.append(row)
            print(
                f"{source.name[:30]:32s} {condition:11s} {row['pages']} 页"
                f" 行级CER {row['cer']:.4f} 行命中 {row['line_match']:.2f}"
                f" 字符召回 {row['char_recall']:.4f} {row['seconds']}s",
                flush=True,
            )

    summary = {}
    for condition in conditions:
        subset = [row for row in rows if row["condition"] == condition and row["cer"] is not None]
        if not subset:
            continue
        truth_chars = sum(row["truth_chars"] for row in subset)
        weighted = sum(row["cer"] * row["truth_chars"] for row in subset) / truth_chars
        weighted_recall = (
            sum(row["char_recall"] * row["truth_chars"] for row in subset) / truth_chars
        )
        total_pages = sum(row["pages"] for row in subset)
        weighted_line_match = (
            sum(row["line_match"] * row["pages"] for row in subset) / total_pages
            if total_pages
            else 0.0
        )
        summary[condition] = {
            "docs": len(subset),
            "pages": total_pages,
            "cer": round(weighted, 4),
            "char_accuracy": round(1 - weighted, 4),
            "char_recall": round(weighted_recall, 4),
            "line_match": round(weighted_line_match, 4),
            "mean_cer": round(sum(row["cer"] for row in subset) / len(subset), 4),
        }

    payload = {
        "tool": "eval_ocr_cer",
        "standard": "印刷体扫描件 CER ≤1% 视为达标；真值取公开 PDF 自带的文本层",
        "summary": summary,
        "rows": rows,
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    if args.markdown:
        lines = [
            "# 扫描件 OCR 精度基线（CER）",
            "",
            "真值来自公开 PDF 的文本层，再渲染成图片并按真实拍摄/扫描条件劣化。",
            "",
            "| 条件 | 文档 | 页数 | 行级 CER | 字符召回 | 行命中 |",
            "|---|---|---|---|---|---|",
        ]
        for condition, item in summary.items():
            lines.append(
                f"| {condition} | {item['docs']} | {item['pages']} | **{item['cer']:.2%}** "
                f"| {item['char_recall']:.2%} | {item['line_match']:.2%} |"
            )
        lines.extend(
            [
                "",
                "> 口径提醒：行级 CER 在表格/多栏页会被「切分方式不同」污染（PDF 文本层按单元格分行、",
                "> OCR 把一行多格连成一行），所以内容指标看**字符召回**；CER ≤1% 需单元格级对齐才能验收。",
            ]
        )
        args.markdown.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
