"""全量真实样本保真基线：把 32 份 PDF 都跑一遍，产出可回归的指标表。

与 `tools/eval_real_fidelity.py` 的区别：那份依赖人工真值文件（目前只有 1 份）。
本工具用**同源文本层**做真值（文本层型 PDF 直接取 PyMuPDF 文本），因此覆盖全部样本；
扫描件没有真值，只冻结输出指纹做「自比回归」，不宣称绝对精度。

    py -3.12 -m tools.eval_fidelity_baseline
    py -3.12 -m tools.eval_fidelity_baseline --output docs/baselines/fidelity_baseline.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import tempfile
import time
from pathlib import Path

from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.factory import build_converter_registry

SAMPLE_DIR = Path("tests/测试文件")
# 大文件单独计时：文本层超过 250 页、扫描件超过 30 页先跳过，避免基线跑一次要半小时。
MAX_TEXT_PAGES = 250
MAX_SCANNED_PAGES = 30


def pdf_pages_and_text(path: Path, *, body_only: bool = False) -> tuple[int, str]:
    """源 PDF 的页数与正文文本。

    页眉页脚在 PDF 里是**每页各画一遍**的正文文本，产物里则只有一份（页眉/页脚区），
    若照原文逐页计入，等于让「不重复」这件事本身扣分。所以这里把重复带文本只计一次，
    与产物口径对齐；对应实现见 `fidelity/page_header.py`。

    `body_only=True` 时再剔掉「图内标注」——图表坐标轴刻度、数据标签这类小字号文字，
    产物里是**跟着整张图一起保留**的（图作为图片落进 Word，标注就在图里，视觉上没丢），
    把它们算进文本召回只会让分数取决于「图里画了多少刻度」，与文字保真无关。
    """
    import pymupdf

    from convert_tool.infrastructure.converters.fidelity.page_header import (
        band_key,
        repeated_band_keys,
    )

    repeated = repeated_band_keys(path)
    seen: set[str] = set()
    lines: list[str] = []
    document = pymupdf.open(str(path))
    try:
        for page in document:
            drawings = _figure_rects(page) if body_only else []
            for block in page.get_text("dict")["blocks"]:
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    text = "".join(span.get("text", "") for span in line.get("spans", []))
                    key = band_key(text)
                    if key in repeated:
                        if key in seen:
                            continue
                        seen.add(key)
                    if drawings and _inside_figure(drawings, line):
                        continue
                    lines.append(text)
        return document.page_count, "\n".join(lines)
    finally:
        document.close()


FIGURE_MIN_PATHS = 8
FIGURE_MAX_SIZE = 11.0


def _figure_rects(page: object) -> list[tuple[float, float, float, float]]:
    """页面里矢量图形的矩形集合（图表、示意图的笔画）。"""
    rects = []
    for drawing in page.get_drawings():  # type: ignore[attr-defined]
        box = drawing["rect"]
        if box.width <= 0 or box.height <= 0:
            continue
        rects.append((box.x0, box.y0, box.x1, box.y1))
    return rects


def _inside_figure(rects: list[tuple[float, float, float, float]], line: dict) -> bool:
    """小字号文字被 ≥8 条图形笔画压着 → 判为图内标注。"""
    spans = line.get("spans", [])
    size = max((span.get("size", 0.0) for span in spans), default=0.0)
    if size >= FIGURE_MAX_SIZE:
        return False
    x0, y0, x1, y1 = line["bbox"]
    hits = 0
    for bx0, by0, bx1, by1 in rects:
        if bx0 < x1 and bx1 > x0 and by0 < y1 and by1 > y0:
            hits += 1
            if hits >= FIGURE_MIN_PATHS:
                return True
    return False


def content_only(text: str) -> str:
    """只保留正文实义字符（中日韩 + 字母 + 数字）。

    真实样本里目录的引导点（`……` 或几十个 `.`）会占掉大半字符数，按原文比召回会
    把「点被合并」误判成「文字丢失」。指标只回答一个问题：正文有没有丢。
    """
    keep = []
    for char in text:
        if char.isdigit() or ("a" <= char.lower() <= "z") or "\u4e00" <= char <= "\u9fff":
            keep.append(char)
    return "".join(keep)


def docx_text(path: Path) -> str:
    """取 DOCX 正文文本，含公式（OMML 的 ``m:t``）与页眉页脚。

    只收 ``w:t`` 会把还原成公式的内容算成丢失，英文论文的字符召回会被压低 6–10%。
    页眉页脚（``word/header*.xml`` / ``footer*.xml``）必须一起收：重复带被搬进页眉区
    后就不再出现在正文里，不读它等于把「整理干净了」记成「丢字了」。
    """
    import re
    import zipfile

    archive = zipfile.ZipFile(path)
    parts = ["word/document.xml"]
    names = archive.namelist()
    parts += sorted(name for name in names if re.fullmatch(r"word/(header|footer)\d*\.xml", name))
    texts: list[str] = []
    for part in parts:
        if part not in names:
            continue
        xml = archive.read(part).decode("utf-8")
        texts.extend(re.findall(r"<[wm]:t[^>]*>([^<]*)</[wm]:t>", xml))
    return "\n".join(texts)


def is_encrypted(path: Path) -> bool:
    import pymupdf

    document = pymupdf.open(str(path))
    try:
        return bool(document.needs_pass)
    finally:
        document.close()


def classify(pages: int, text: str) -> tuple[str, str]:
    """返回 (类型, 跳过原因)。"""
    has_text = len(text.strip()) > 50
    if has_text and pages > MAX_TEXT_PAGES:
        return "text", f"文本层 {pages} 页，超过基线门限 {MAX_TEXT_PAGES}"
    if not has_text and pages > MAX_SCANNED_PAGES:
        return "scanned", f"扫描件 {pages} 页，超过基线门限 {MAX_SCANNED_PAGES}（OCR 约 4 秒/页）"
    return ("text" if has_text else "scanned"), ""


def evaluate(name: str, workspace: Path, directory: Path = SAMPLE_DIR) -> dict:
    from tools.eval_conversion import char_recall, ordered_ngram_recall

    source = directory / name
    if is_encrypted(source):
        row: dict = {"pages": None, "kind": "encrypted", "status": "skipped"}
        row["reason"] = "加密 PDF，需要用户密码才能评估"
        return row
    pages, reference = pdf_pages_and_text(source)
    kind, skip_reason = classify(pages, reference)
    row: dict = {
        "pages": pages,
        "kind": kind,
        "source_mb": round(source.stat().st_size / 1048576, 2),
    }
    if skip_reason:
        row["status"] = "skipped"
        row["reason"] = skip_reason
        return row

    started = time.perf_counter()
    if kind == "text":
        key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
        output = workspace / f"{source.stem}.docx"
        build_converter_registry().resolve(key).convert(ConversionContext(key, source, output))
        produced = docx_text(output)
        import zipfile

        xml = zipfile.ZipFile(output).read("word/document.xml").decode("utf-8")
        row["omml_math"] = xml.count("<m:oMath")
        row["images"] = xml.count("<pic:pic")
        _, produced_ref = pages, produced
    else:
        # 扫描件走 OCR 引擎（PDF→TXT 转换器要求文本层，不负责识别）
        from convert_tool.infrastructure.ocr.factory import build_runtime_ocr_engine

        output = None
        pages_result = build_runtime_ocr_engine(render_zoom=2.0).recognize(source)
        produced_ref = "\n".join("\n".join(page.lines) for page in pages_result)
        produced = produced_ref
    row["seconds"] = round(time.perf_counter() - started, 2)
    if output is not None:
        row["output_mb"] = round(output.stat().st_size / 1048576, 2)

    row["produced_chars"] = len(content_only(produced_ref))
    if kind == "text":
        ref_content = content_only(reference)
        prod_content = content_only(produced)
        row["reference_chars"] = len(ref_content)
        row["char_recall"] = round(char_recall(ref_content, prod_content), 4)
        row["ordered_ngram_recall"] = round(ordered_ngram_recall(ref_content, prod_content), 4)
        if row["char_recall"] < 1.0:
            # 同一份样本再按「正文口径」算一次：剔掉图内标注（图作为图片保留，标注在图里）。
            _, body_reference = pdf_pages_and_text(source, body_only=True)
            body_content = content_only(body_reference)
            row["body_chars"] = len(body_content)
            row["body_recall"] = round(char_recall(body_content, prod_content), 4)
    else:
        # 扫描件无真值：冻结输出指纹，后续改动只要指纹变了就提示人工复核。
        row["ocr_fingerprint"] = hashlib.sha256(produced.encode("utf-8")).hexdigest()[:16]
    row["status"] = "ok"
    return row


def _worker(name: str, directory: str, out_path: str) -> None:
    """子进程跑单份样本，结果写文件；主进程负责超时控制。"""
    try:
        row = evaluate(name, Path(tempfile.mkdtemp(prefix="eval-sample-")), Path(directory))
    except Exception as error:  # noqa: BLE001 - 交给主进程统一记录
        row = {"status": "error", "reason": f"{type(error).__name__}: {error}"}
    Path(out_path).write_text(json.dumps(row, ensure_ascii=False), encoding="utf-8")


def evaluate_with_timeout(name: str, directory: Path, timeout: float) -> dict:
    """带超时评估：某些复杂 PDF 会让 pdf2docx 长时间不返回，不能拖住整表。"""
    import multiprocessing

    out = Path(tempfile.mkdtemp(prefix="eval-row-")) / "row.json"
    process = multiprocessing.Process(target=_worker, args=(name, str(directory), str(out)))
    process.start()
    process.join(timeout)
    if process.is_alive():
        process.terminate()
        process.join(10)
        return {"status": "timeout", "reason": f"单份转换超过 {timeout:.0f} 秒，已跳过"}
    if out.is_file():
        return json.loads(out.read_text(encoding="utf-8"))
    return {"status": "error", "reason": f"子进程退出码 {process.exitcode}"}


def run(
    only: str | None = None,
    directory: Path = SAMPLE_DIR,
    exclude: str | None = None,
    checkpoint: Path | None = None,
    timeout: float = 0,
) -> dict:
    files = sorted(directory.glob("*.pdf"))
    if only:
        files = [path for path in files if only in path.name]
    if exclude:
        files = [path for path in files if exclude not in path.name]
    rows: dict[str, dict] = {}
    if checkpoint is not None:
        checkpoint.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="eval-baseline-") as folder:
        workspace = Path(folder)
        for path in files:
            try:
                if timeout > 0:
                    rows[path.name] = evaluate_with_timeout(path.name, directory, timeout)
                else:
                    rows[path.name] = evaluate(path.name, workspace, directory)
            except Exception as error:  # 单份失败不应打断整表
                rows[path.name] = {"status": "error", "reason": f"{type(error).__name__}: {error}"}
            print(f"{path.name[:40]:<42} {rows[path.name].get('status')}", flush=True)
            if checkpoint is not None:
                # 逐份落盘：跑一半被打断也能保住已完成的数据
                checkpoint.write_text(
                    json.dumps(
                        {"generated_at": time.strftime("%Y-%m-%d %H:%M"), "samples": rows},
                        ensure_ascii=False,
                        indent=2,
                    )
                    + "\n",
                    encoding="utf-8",
                )
    return {"generated_at": time.strftime("%Y-%m-%d %H:%M"), "samples": rows}


def category_of(name: str) -> str:
    """按文件名归类别，用于分组看精度：证件/发票/个人材料/扫描件/公开语料。

    本地私有样本（发票、身份证、手写拍照）只在本机评测，不入库；
    公开语料用 `公开-` 前缀区分，可对外复核。
    """
    rules = [
        ("证件", ("身份证", "户口", "护照", "驾照", "社保卡")),
        ("发票", ("发票", "fapiao")),
        ("医疗", ("病例", "病历", "诊断", "处方", "检查报告")),
        ("个人材料", ("手写", "手机拍照", "承诺书", "证明", "评审表", "资质")),
        ("公开语料", ("公开-",)),
        ("扫描件", ("扫描", "图片扫描", "带水印")),
    ]
    for label, keywords in rules:
        if any(keyword in name for keyword in keywords):
            return label
    return "普通文档"


def summarize(payload: dict) -> str:
    rows = payload["samples"]
    ok = [r for r in rows.values() if r.get("status") == "ok"]
    text = [r for r in ok if r["kind"] == "text"]
    lines = [
        f"样本 {len(rows)} 份：成功 {len(ok)}，跳过 {sum(1 for r in rows.values() if r.get('status') == 'skipped')}",
        "",
        "| 样本 | 页 | 类型 | 字符召回 | 正文召回 | 顺序3gram | OMML | 耗时 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for name, row in rows.items():
        if row.get("status") != "ok":
            lines.append(
                f"| {name} | {row.get('pages', '-')} | {row.get('kind', '-')} | {row.get('status')} | | | | |"
            )
            continue
        lines.append(
            f"| {name} | {row['pages']} | {row['kind']} | {row.get('char_recall', '-')} | "
            f"{row.get('body_recall', row.get('char_recall', '-'))} | "
            f"{row.get('ordered_ngram_recall', '-')} | {row.get('omml_math', '-')} | {row['seconds']}s |"
        )
    if text:
        avg = sum(r["char_recall"] for r in text) / len(text)
        worst = min(text, key=lambda r: r["char_recall"])
        body_scores = [r.get("body_recall", r["char_recall"]) for r in text]
        body_avg = sum(body_scores) / len(body_scores)
        lines += [
            "",
            f"文本层样本 {len(text)} 份，平均字符召回 **{avg:.4f}**（最低 {worst['char_recall']}）；"
            f"正文口径（剔图内标注）平均 **{body_avg:.4f}**，最低 {min(body_scores):.4f}",
        ]

    grouped: dict[str, list[dict]] = {}
    for name, row in rows.items():
        grouped.setdefault(category_of(name), []).append(row)
    lines += [
        "",
        "| 类别 | 份数 | 文本层份数 | 平均字符召回 | 最低 |",
        "|---|---|---|---|---|",
    ]
    for label in sorted(grouped):
        members = grouped[label]
        scored = [row["char_recall"] for row in members if row.get("char_recall") is not None]
        average = f"{sum(scored) / len(scored):.4f}" if scored else "-"
        lines.append(
            f"| {label} | {len(members)} | {len(scored)} | {average} | {min(scored) if scored else '-'} |"
        )
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--only", default=None, help="只跑文件名包含该子串的样本")
    parser.add_argument("--exclude", default=None, help="跳过文件名包含该子串的样本")
    parser.add_argument(
        "--timeout",
        type=float,
        default=0,
        help="单份样本超时秒数（0 表示不限制）；复杂 PDF 建议 180",
    )
    parser.add_argument("--markdown", type=Path)
    parser.add_argument(
        "--dir", type=Path, default=SAMPLE_DIR, help="样本目录，默认 tests/测试文件"
    )
    args = parser.parse_args()

    payload = run(args.only, args.dir, args.exclude, args.output, args.timeout)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"\n已写入 {args.output}")
    table = summarize(payload)
    print("\n" + table)
    if args.markdown is not None:
        args.markdown.parent.mkdir(parents=True, exist_ok=True)
        args.markdown.write_text(table + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
