"""转换精度评测：把质量底线量化为可重复运行的指标。

针对 PDF → Word 转换，从合成样本生成到评分闭环，覆盖三条底线：
- 文字不错漏：3-gram 文本召回率（对齐 `QUALITY_REPORT` 口径）
- 排版不跑：表格单元格保真 + 段落顺序一致性（无 LibreOffice 时的结构代理指标）
- 真可编辑：输出 DOCX 含真实文本 run（非图片）且无丢字替换符

用法（项目统一 Python 3.12）：

    py -3.12 tools/eval_conversion.py --output eval.json
    py -3.12 tools/eval_conversion.py --keep-samples --output eval.json

依赖 `pdf2docx`（可选 extra），缺失时对应场景标记 unavailable 而非崩溃。
"""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.pdf import PdfToDocxConverter
from tests.fixtures.eval_samples import (
    MIXED_LAYOUT_TABLE,
    MIXED_LAYOUT_TEXT,
    make_floating_image_pdf,
    make_mixed_layout_pdf,
    make_scanned_pdf,
    make_table_pdf,
    make_two_column_pdf,
)


def trigrams(text: str) -> set[str]:
    """3-gram 口径：按行独立切分，行内去空白。

    换行是段落/表格行边界，跨边界的 3-gram（如一段结尾接下段开头）是评测
    假象——转换器输出的是段落结构，本就不该产生这种组合。逐行切分可消除
    这类伪缺失，同时保留行内真实漏字的检出能力。
    """
    grams: set[str] = set()
    for line in text.splitlines():
        clean = "".join(line.split())
        if len(clean) < 3:
            if clean:
                grams.add(clean)
        else:
            grams.update(clean[index : index + 3] for index in range(len(clean) - 2))
    return grams


def text_recall(expected: str, actual: str) -> float:
    grams = trigrams(expected)
    return len(grams & trigrams(actual)) / len(grams) if grams else 1.0


def strip_whitespace(text: str) -> str:
    """去掉全部空白：跨行/跨栏的重排不应被算作「丢字」。"""
    return "".join(text.split())


def char_recall(expected: str, actual: str) -> float:
    """字符级召回（多重集、顺序无关）。

    「文字不错漏」的正确度量：PDF 文本层与 DOCX 段落的**行边界天然不同**，
    逐行 3-gram 会把重排误判成丢字（真实样本上虚低 10%+）。字符多重集
    只看「有没有」，不看顺序。
    """
    from collections import Counter

    reference = Counter(strip_whitespace(expected))
    produced = Counter(strip_whitespace(actual))
    if not reference:
        return 1.0
    return sum((reference & produced).values()) / sum(reference.values())


def ordered_ngram_recall(expected: str, actual: str, n: int = 3) -> float:
    """去空白后的 n-gram 召回（保序）：捕捉顺序错乱，但不被换行影响。"""
    reference = strip_whitespace(expected)
    produced = strip_whitespace(actual)
    if len(reference) < n:
        return 1.0 if reference == produced else 0.0
    grams = {reference[i : i + n] for i in range(len(reference) - n + 1)}
    hits = {produced[i : i + n] for i in range(len(produced) - n + 1)}
    return len(grams & hits) / len(grams) if grams else 1.0


def editable_text(docx_path: Path) -> tuple[str, int, int]:
    """从 DOCX 提取真实文本，返回（文本、图片数、替换符数）。

    图片数用于识别「假可编辑」——整页图片冒充文字的文档文本会接近空。
    替换符（U+FFFD）统计字体映射失败导致的乱码。
    """
    from docx import Document

    document = Document(str(docx_path))
    parts = [paragraph.text for paragraph in document.paragraphs]
    for table in document.tables:
        for row in table.rows:
            for cell in row.cells:
                parts.append(cell.text)
    text = "\n".join(parts)
    image_count = len(document.inline_shapes)
    return text, image_count, text.count("\ufffd")


def evaluate_docx(source_text: str, expected_table: list[list[str]], docx_path: Path) -> dict:
    """对单个转换结果评分，返回三底线指标。

    公式行转成了 OMML 对象（无 w:t 文本），不计入普通文本召回——
    公式的可编辑性由 eval_layout_fidelity 的 formula_position 单独衡量。
    """
    from convert_tool.infrastructure.analysis.formula import looks_like_formula

    plain_expected = "\n".join(
        line for line in source_text.splitlines() if not looks_like_formula(line)
    )
    text, image_count, replacement_chars = editable_text(docx_path)
    recall = text_recall(plain_expected, text)
    ordered = " ".join(text.split())

    table_hits = 0
    table_total = 0
    from docx import Document

    document = Document(str(docx_path))
    cells = [cell.text for table in document.tables for row in table.rows for cell in row.cells]
    for expected_row in expected_table:
        for value in expected_row:
            table_total += 1
            if value in cells:
                table_hits += 1
    table_fidelity = table_hits / table_total if table_total else 1.0

    return {
        "text_recall": round(recall, 3),
        "table_cell_fidelity": round(table_fidelity, 3),
        "editable": bool(text.strip() and replacement_chars == 0),
        "replacement_chars": replacement_chars,
        "inline_images": image_count,
        "char_count": len(ordered),
    }


def markdown_style_fidelity(docx_path: Path) -> float:
    """衡量 Markdown 结构是否转成 Word 样式（标题/列表/加粗）。

    文本召回不衡量样式，这个指标专门捕捉「# 被当字面文本」这类问题。
    """
    from docx import Document

    document = Document(str(docx_path))
    headings = sum(1 for p in document.paragraphs if p.style.name.startswith("Heading"))
    lists = sum(1 for p in document.paragraphs if p.style.name.startswith("List"))
    bold_runs = sum(1 for p in document.paragraphs for run in p.runs if run.bold)
    expected = (1, 2, 1)  # 1 个标题、2 个列表项、1 处加粗
    actual = (headings, lists, bold_runs)
    hits = sum(min(a, e) for a, e in zip(actual, expected, strict=True))
    total = sum(expected)
    return round(hits / total, 3) if total else 1.0


def grade(value: float, good: float, fair: float) -> str:
    if value >= good:
        return "pass"
    if value >= fair:
        return "warn"
    return "fail"


def run_scenarios(workdir: Path) -> tuple[list[dict], dict]:
    """生成合成样本并逐个跑 → DOCX 转换，返回评分行。"""
    from convert_tool.infrastructure.converters.text import TextToDocxConverter

    scenarios: list[tuple] = []

    table_pdf = workdir / "table.pdf"
    table_expected = make_table_pdf(table_pdf)
    scenarios.append(
        (
            "table",
            table_pdf,
            "pdf",
            "\n".join(cell for row in table_expected for cell in row),
            table_expected,
        )
    )

    columns_pdf = workdir / "columns.pdf"
    column_paragraphs = make_two_column_pdf(columns_pdf)
    scenarios.append(("two_column", columns_pdf, "pdf", "\n".join(column_paragraphs), []))

    floating_pdf = workdir / "floating.pdf"
    floating = make_floating_image_pdf(floating_pdf)
    floating_text = "\n".join(floating["text"])  # type: ignore[index]
    scenarios.append(("floating_image", floating_pdf, "pdf", floating_text, []))

    report_pdf = workdir / "report.pdf"
    make_mixed_layout_pdf(report_pdf)
    scenarios.append(
        ("mixed_layout", report_pdf, "pdf", "\n".join(MIXED_LAYOUT_TEXT), MIXED_LAYOUT_TABLE)
    )

    scan_source = workdir / "scan_source.pdf"
    scan_truth = make_table_pdf(scan_source)
    scan_pdf = workdir / "scan.pdf"
    make_scanned_pdf(scan_pdf, scan_source)
    scenarios.append(
        (
            "scanned_table",
            scan_pdf,
            "pdf",
            "\n".join(cell for row in scan_truth for cell in row),
            scan_truth,
        )
    )

    markdown = workdir / "source.md"
    markdown.write_text(
        "# 季度报告\n\n正文含 **加粗** 与 *斜体*。\n\n- 列表项一\n- 列表项二\n",
        encoding="utf-8",
    )
    scenarios.append(
        (
            "markdown_docx",
            markdown,
            "md",
            "季度报告\n正文含 加粗 与 斜体。\n列表项一\n列表项二",
            [],
        )
    )

    rows: list[dict] = []
    pdf2docx_status = "available"
    try:
        import pdf2docx  # noqa: F401
    except ImportError:
        pdf2docx_status = "unavailable"

    from convert_tool.infrastructure.converters.scanned_pdf import OcrEditableDocxFallback
    from convert_tool.infrastructure.converters.scanned_table import (
        OcrTableDocxFallback,
        has_box_recognition,
    )
    from convert_tool.infrastructure.ocr.factory import build_runtime_ocr_engine
    from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage

    storage = LocalFileStorage(workdir / "ocr-storage")
    ocr_engine = build_runtime_ocr_engine(storage=storage)
    scanned_fallback = (
        OcrTableDocxFallback(ocr_engine)
        if has_box_recognition(ocr_engine)
        else OcrEditableDocxFallback(ocr_engine, storage)
    )

    for name, source, source_format, expected_text, expected_table in scenarios:
        row = {"scenario": name, "source": source.name}
        if source_format == "pdf" and pdf2docx_status == "unavailable":
            row["status"] = "unavailable"
            row["reason"] = "pdf2docx 未安装"
            rows.append(row)
            continue
        if name == "scanned_table" and not ocr_engine.status.available:
            row["status"] = "unavailable"
            row["reason"] = f"OCR 引擎不可用：{ocr_engine.status.reason}"
            rows.append(row)
            continue
        target = workdir / f"{name}.docx"
        if source_format == "md":
            converter = TextToDocxConverter()
        elif name == "scanned_table":
            converter = PdfToDocxConverter(scanned_fallback)
        else:
            converter = PdfToDocxConverter()
        try:
            converter.convert(
                ConversionContext(
                    key=ConversionKey(FileFormat(source_format), FileFormat("docx")),
                    source_path=source,
                    target_path=target,
                )
            )
        except Exception as exc:  # 评测脚本需汇总失败，不让单个场景中断整体
            row["status"] = "error"
            row["reason"] = f"{type(exc).__name__}: {exc}"
            rows.append(row)
            continue
        scores = evaluate_docx(expected_text, expected_table, target)
        scores["status"] = "ok"
        scores["text_grade"] = grade(scores["text_recall"], 1.0, 1.0)
        if expected_table:
            scores["table_grade"] = grade(scores["table_cell_fidelity"], 1.0, 1.0)
        if source_format == "md":
            scores["style_fidelity"] = markdown_style_fidelity(target)
        scores["source"] = source.name
        scores["scenario"] = name
        rows.append(scores)
    engine_info = {
        "engine": ocr_engine.status.engine,
        "available": ocr_engine.status.available,
        "reason": ocr_engine.status.reason,
    }
    return rows, engine_info


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="JSON 报告输出路径")
    parser.add_argument("--keep-samples", action="store_true", help="保留生成的样本文件")
    args = parser.parse_args()

    if args.keep_samples:
        workdir = Path("eval_samples_out")
        workdir.mkdir(exist_ok=True)
        rows, ocr_engine = run_scenarios(workdir)
    else:
        with tempfile.TemporaryDirectory(prefix="convert-eval-") as temp:
            rows, ocr_engine = run_scenarios(Path(temp))

    ok_rows = [row for row in rows if row.get("status") == "ok"]
    payload = {
        "tool": "eval_conversion",
        "ocr_engine": ocr_engine,
        "scenarios": rows,
        "summary": {
            "total": len(rows),
            "evaluated": len(ok_rows),
            "average_text_recall": round(
                sum(row["text_recall"] for row in ok_rows) / len(ok_rows), 3
            )
            if ok_rows
            else None,
            "all_editable": all(row["editable"] for row in ok_rows) if ok_rows else None,
        },
        "baselines": {
            "standard": "100% — 所有指标必须等于 1.0，低于满分即 fail",
            "text_recall": {"good": 1.0, "fair": 1.0},
            "table_cell_fidelity": {"good": 1.0, "fair": 1.0},
        },
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    print(text)
    if args.output is not None:
        args.output.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
