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


def pdf_pages_and_text(path: Path) -> tuple[int, str]:
    import pymupdf

    document = pymupdf.open(str(path))
    try:
        text = "\n".join(page.get_text("text") for page in document)
        return document.page_count, text
    finally:
        document.close()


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
    """取 DOCX 正文文本，含公式（OMML 的 ``m:t``）。

    只收 ``w:t`` 会把还原成公式的内容算成丢失，英文论文的字符召回会被压低 6–10%。
    """
    import re
    import zipfile

    xml = zipfile.ZipFile(path).read("word/document.xml").decode("utf-8")
    return "\n".join(re.findall(r"<[wm]:t[^>]*>([^<]*)</[wm]:t>", xml))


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
    else:
        # 扫描件无真值：冻结输出指纹，后续改动只要指纹变了就提示人工复核。
        row["ocr_fingerprint"] = hashlib.sha256(produced.encode("utf-8")).hexdigest()[:16]
    row["status"] = "ok"
    return row


def run(only: str | None = None, directory: Path = SAMPLE_DIR) -> dict:
    files = sorted(directory.glob("*.pdf"))
    if only:
        files = [path for path in files if only in path.name]
    rows: dict[str, dict] = {}
    with tempfile.TemporaryDirectory(prefix="eval-baseline-") as folder:
        workspace = Path(folder)
        for path in files:
            try:
                rows[path.name] = evaluate(path.name, workspace, directory)
            except Exception as error:  # 单份失败不应打断整表
                rows[path.name] = {"status": "error", "reason": f"{type(error).__name__}: {error}"}
            print(f"{path.name[:40]:<42} {rows[path.name].get('status')}", flush=True)
    return {"generated_at": time.strftime("%Y-%m-%d %H:%M"), "samples": rows}


def summarize(payload: dict) -> str:
    rows = payload["samples"]
    ok = [r for r in rows.values() if r.get("status") == "ok"]
    text = [r for r in ok if r["kind"] == "text"]
    lines = [
        f"样本 {len(rows)} 份：成功 {len(ok)}，跳过 {sum(1 for r in rows.values() if r.get('status') == 'skipped')}",
        "",
        "| 样本 | 页 | 类型 | 字符召回 | 顺序3gram | OMML | 耗时 |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, row in rows.items():
        if row.get("status") != "ok":
            lines.append(
                f"| {name} | {row.get('pages', '-')} | {row.get('kind', '-')} | {row.get('status')} | | | |"
            )
            continue
        lines.append(
            f"| {name} | {row['pages']} | {row['kind']} | {row.get('char_recall', '-')} | "
            f"{row.get('ordered_ngram_recall', '-')} | {row.get('omml_math', '-')} | {row['seconds']}s |"
        )
    if text:
        avg = sum(r["char_recall"] for r in text) / len(text)
        worst = min(text, key=lambda r: r["char_recall"])
        lines += [
            "",
            f"文本层样本 {len(text)} 份，平均字符召回 **{avg:.4f}**，最低 {worst['char_recall']}",
        ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--only", default=None, help="只跑文件名包含该子串的样本")
    parser.add_argument("--markdown", type=Path)
    parser.add_argument(
        "--dir", type=Path, default=SAMPLE_DIR, help="样本目录，默认 tests/测试文件"
    )
    args = parser.parse_args()

    payload = run(args.only, args.dir)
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
