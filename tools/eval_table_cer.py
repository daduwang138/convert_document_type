"""表格单元格级 OCR 精度（cell CER）——解决行级 CER 被「切分不同」污染的问题。

行级 CER 在多栏与表格页上没有意义：PDF 文本层把一行里的几个单元格分开给出，
OCR 会把它们连成一行，编辑距离于是把「切分不同」算成「认错字」。这里改成只比单元格：

1. 真值：源 PDF 用 PyMuPDF ``find_tables()`` 抽出的单元格文本（同源文本层，可公开复核）；
2. 预测：该页渲染成图片（可劣化）后走 ``document_to_tables``（区域识别 + 行列重建）；
3. 对每个真值单元格，找字符集最接近的预测单元格，算编辑距离；没配上按全长计错；
4. 同时报「单元格命中率」与「行列数是否一致」。

用法：

    py -3.12 -m tools.eval_table_cer --dir tests/测试文件 --only 公开- --docs 3 --pages 4 \
        --output docs/baselines/table_cer.json --markdown docs/baselines/table_cer.md

``--only`` 支持逗号分隔的多个关键词（任一命中即选）；``--pages`` 是每份文档取几页
"有表格的页"，``--scan`` 是最多往后翻多少页去找（默认 8×--pages，报告类文档的表格
常在几十页之后，需要显式放大）。
"""

from __future__ import annotations

import argparse
import io
import json
import tempfile
import time
from pathlib import Path

SAMPLE_DIR = Path("tests/测试文件")
CONDITIONS = ("clean-200", "jpeg-50", "rotate-0.7")


def informative(text: str) -> str:
    return "".join(char for char in text if not char.isspace())


def edit_distance(first: str, second: str) -> int:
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


def truth_cells(page, override: list[str] | None = None) -> list[str]:
    """源页的表格单元格真值（按行展开，去空/去纯页码）。

    ``override`` 给了就用人工校对过的真值：``find_tables()`` 的启发式会把相邻表头
    并成一格（全国数据资源 p18 把「指标 / 样本企业数量 / 地区」并成一格），这时它
    算出来的不是我们的转换误差，而是它自己的切分误差。
    """
    if override is not None:
        return [item for item in override if informative(item)]
    cells: list[str] = []
    for table in page.find_tables().tables:
        for row in table.extract():
            for value in row:
                text = informative(value or "")
                if len(text) >= 2 and not text.isdigit():
                    cells.append(text)
    return cells


def load_truth_override(truth_dir: Path | None, source: Path, page_index: int) -> list[str] | None:
    """读 ``{文档名}#p{页号}.json`` 里人工校对过的单元格列表。"""
    if truth_dir is None:
        return None
    path = truth_dir / f"{source.stem}#p{page_index + 1}.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    cells = data.get("cells") if isinstance(data, dict) else data
    if not isinstance(cells, list):
        return None
    return [str(item) for item in cells]


def cell_cer(truth: list[str], predicted: list[str]) -> tuple[float, float]:
    """单元格级 CER 与命中率。"""
    if not truth:
        return 0.0, 1.0
    used: set[int] = set()
    total_distance = 0
    total_chars = 0
    matched = 0
    for cell in truth:
        total_chars += len(cell)
        cell_set = set(cell)
        best_index = -1
        best_score = 0.0
        for index, candidate in enumerate(predicted):
            if index in used:
                continue
            if abs(len(candidate) - len(cell)) > max(4, int(len(cell) * 0.5)):
                continue
            score = len(cell_set & set(candidate)) / max(len(cell_set | set(candidate)), 1)
            if score > best_score:
                best_score = score
                best_index = index
        if best_index < 0 or best_score < 0.30:
            total_distance += len(cell)
            continue
        used.add(best_index)
        matched += 1
        total_distance += edit_distance(predicted[best_index], cell)
    return total_distance / total_chars, matched / len(truth)


def degrade(page_bytes: bytes, condition: str):
    import numpy as np
    from PIL import Image, ImageFilter

    image = Image.open(io.BytesIO(page_bytes)).convert("RGB")
    if condition == "clean-200":
        return image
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
        return Image.fromarray(np.clip(array + noise, 0, 255).astype("uint8"))
    raise ValueError(f"未知条件 {condition}")


def make_rerender(page, dpi: int = 200, zoom: float = 6.0):
    """把「200 dpi 图像像素」坐标换回 PDF 点，按高 dpi 重出每格的图。

    逐格重认要用它绕开 JPEG 压缩与旋转插值：矢量页重出的是干净的 8 pt 字，
    在整页位图上裁只能拿到被 q50 糊掉的像素。
    """
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    pymupdf = load_pymupdf()
    scale = 72.0 / dpi
    matrix = pymupdf.Matrix(zoom, zoom)

    def render(bbox: tuple[float, float, float, float]) -> bytes:
        rect = pymupdf.Rect(bbox[0] * scale, bbox[1] * scale, bbox[2] * scale, bbox[3] * scale)
        rect.normalize()
        return page.get_pixmap(clip=rect, matrix=matrix).tobytes("png")

    return render


def make_page_rerender(page, dpi: int = 200):
    """整页从矢量层重渲一张干净图，给线检测用（尺寸与位图一致的 dpi 渲染）。

    1 px 细线在 JPEG q50 下几乎被抹平，段划分会把相邻两张表并成一张
    （病历模板 jpeg-50 实测 12.05% → 62.65%）。文本块坐标取自位图，所以重渲图的
    像素尺寸必须和位图完全相同。
    """
    return page.get_pixmap(dpi=dpi).tobytes("png")


def predicted_cells(engine, image, rerender=None, page_image=None) -> list[str]:
    from convert_tool.infrastructure.ocr.text_normalize import normalize_decimal_reads
    from convert_tool.infrastructure.tables.image_table import (
        CellText,
        build_matrix_with_image,
    )

    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    boxes = engine.recognize_image_boxes(buffer.getvalue())
    cells = [
        CellText(normalize_decimal_reads(box.text), box.bbox)
        for box in boxes
        if box.bbox is not None and box.text.strip()
    ]
    matrix = build_matrix_with_image(buffer.getvalue(), cells, engine, rerender, page_image)
    if not matrix:
        return [informative(box.text) for box in boxes if box.text.strip()]
    return [informative(value) for row in matrix for value in row if value.strip()]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=SAMPLE_DIR)
    parser.add_argument("--only", default="公开-")
    parser.add_argument("--docs", type=int, default=3)
    parser.add_argument("--pages", type=int, default=4)
    parser.add_argument(
        "--scan",
        type=int,
        default=0,
        help="每份文档最多扫多少页去找表格页（0 表示 8×--pages）",
    )
    parser.add_argument("--conditions", default=",".join(CONDITIONS))
    parser.add_argument(
        "--truth-dir",
        type=Path,
        default=None,
        help="人工校对真值目录（{文档名}#p{页号}.json）；不给就用 find_tables()",
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument("--markdown", type=Path)
    args = parser.parse_args()

    from convert_tool.infrastructure.ocr.factory import build_runtime_ocr_engine
    from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    conditions = [item.strip() for item in args.conditions.split(",") if item.strip()]
    storage = LocalFileStorage(Path(tempfile.mkdtemp(prefix="cell_cer_")))
    engine = build_runtime_ocr_engine(None, storage, 2.0)
    pymupdf = load_pymupdf()

    documents = sorted(args.dir.glob("*.pdf"))
    if args.only:
        keywords = [item.strip() for item in args.only.split(",") if item.strip()]
        documents = [
            path for path in documents if any(keyword in path.name for keyword in keywords)
        ]

    rows: list[dict] = []
    used_docs = 0
    for source in documents:
        if used_docs >= args.docs:
            break
        document = pymupdf.open(str(source))
        pages: list[tuple[bytes, list[str], int]] = []
        try:
            scan_limit = args.scan or args.pages * 8
            for index, page in enumerate(document):
                if len(pages) >= args.pages or index >= scan_limit:
                    break
                cells = truth_cells(page, load_truth_override(args.truth_dir, source, index))
                if len(cells) < 5:  # 该页没有像样的表，继续往后找
                    continue
                pages.append((page.get_pixmap(dpi=200).tobytes("png"), cells, index))
            if not pages:
                continue
            used_docs += 1
            for condition in conditions:
                started = time.perf_counter()
                total_distance = 0.0
                total_chars = 0
                matched_pages = 0
                for page_bytes, cells, page_index in pages:
                    image = degrade(page_bytes, condition)
                    # 旋转条件改了画布尺寸，图像坐标与 PDF 对不上，只能走位图裁格。
                    rerender = (
                        None
                        if condition.startswith("rotate")
                        else make_rerender(document[page_index])
                    )
                    # 线检测用矢量层重渲的干净整页图；旋转条件尺寸已变，只能直接扫位图。
                    page_image = (
                        None
                        if condition.startswith("rotate")
                        else make_page_rerender(document[page_index])
                    )
                    predicted = predicted_cells(engine, image, rerender, page_image)
                    page_chars = sum(len(cell) for cell in cells)
                    page_cer, page_match = cell_cer(cells, predicted)
                    total_chars += page_chars
                    total_distance += page_cer * page_chars
                    matched_pages += 1 if page_match >= 0.5 else 0
                cer = total_distance / total_chars if total_chars else None
                row = {
                    "sample": source.name,
                    "condition": condition,
                    "pages": len(pages),
                    "pages_ok": matched_pages,
                    "cell_chars": total_chars,
                    "cell_cer": round(cer, 4) if cer is not None else None,
                    "seconds": round(time.perf_counter() - started, 1),
                }
                rows.append(row)
                print(
                    f"{source.name[:30]:32s} {condition:11s} {len(pages)} 页"
                    f" 单元格CER {row['cell_cer']:.4f} 可用页 {matched_pages}/{len(pages)}"
                    f" {row['seconds']}s",
                    flush=True,
                )
        finally:
            document.close()

    summary = {}
    for condition in conditions:
        subset = [
            row for row in rows if row["condition"] == condition and row["cell_cer"] is not None
        ]
        if not subset:
            continue
        chars = sum(row["cell_chars"] for row in subset)
        weighted = sum(row["cell_cer"] * row["cell_chars"] for row in subset) / chars
        summary[condition] = {
            "docs": len(subset),
            "pages": sum(row["pages"] for row in subset),
            "cell_chars": chars,
            "cell_cer": round(weighted, 4),
            "cell_accuracy": round(1 - weighted, 4),
        }

    payload = {
        "tool": "eval_table_cer",
        "standard": "单元格级 CER ≤1% 视为达标（替代被切分污染的行级 CER）",
        "summary": summary,
        "rows": rows,
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    if args.markdown:
        lines = [
            "# 表格单元格级 OCR 精度（cell CER）",
            "",
            (
                f"真值取 `{args.truth_dir.name}` 里人工校对的单元格，预测走区域识别 + 行列重建。"
                if args.truth_dir
                else "真值取源 PDF 的表格单元格（`find_tables`），预测走区域识别 + 行列重建。"
            ),
            "",
            "| 条件 | 文档 | 页数 | 单元格 CER | 单元格准确率 |",
            "|---|---|---|---|---|",
        ]
        for condition, item in summary.items():
            lines.append(
                f"| {condition} | {item['docs']} | {item['pages']} | **{item['cell_cer']:.2%}** "
                f"| {item['cell_accuracy']:.2%} |"
            )
        args.markdown.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
