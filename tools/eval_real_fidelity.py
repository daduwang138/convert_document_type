"""真实样本转换保真门禁：把「文字不错漏 / 排版不跑」推到真实文档。

合成样本门禁（`tools/eval_conversion.py`）能覆盖已知缺陷，但真实论文的
版面复杂度远高于合成样本。本工具对 `tests/测试文件/` 下的真实样本跑
PDF → Word，用**与行边界无关**的指标衡量，并校验关键内容与公式符号。

真值配置在 `tests/测试文件/fidelity_truth.json`（含个人信息，该目录已
gitignore）。配置或样本缺失时跳过而非伪造通过。

    py -3.12 -m tools.eval_real_fidelity
    py -3.12 -m tools.eval_real_fidelity --output fidelity.json
"""

from __future__ import annotations

import argparse
import json
import tempfile
import zipfile
from pathlib import Path

from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.factory import build_converter_registry

SAMPLE_DIR = Path("tests/测试文件")
TRUTH_FILE = SAMPLE_DIR / "fidelity_truth.json"


def load_truth() -> dict:
    if not TRUTH_FILE.is_file():
        return {}
    payload = json.loads(TRUTH_FILE.read_text(encoding="utf-8"))
    return payload.get("samples", {})


def pdf_text(path: Path) -> str:
    import pymupdf

    document = pymupdf.open(str(path))
    try:
        return "\n".join(page.get_text("text") for page in document)
    finally:
        document.close()


def docx_text(path: Path) -> str:
    xml = zipfile.ZipFile(path).read("word/document.xml").decode("utf-8")
    import re

    # 公式转成 OMML 后文字在 m:t 中，与 w:t 一样属于可见正文，不能漏算。
    return "\n".join(re.findall(r"<(?:w|m):t[^>]*>([^<]*)</(?:w|m):t>", xml))


def omml_count(path: Path) -> int:
    xml = zipfile.ZipFile(path).read("word/document.xml").decode("utf-8")
    return xml.count("<m:oMath")


def evaluate(name: str, spec: dict, workspace: Path) -> dict:
    from tools.eval_conversion import char_recall, ordered_ngram_recall, strip_whitespace

    source = SAMPLE_DIR / name
    target = spec.get("target", "docx")
    output = workspace / f"{Path(name).stem}.{target}"
    key = ConversionKey(FileFormat("pdf"), FileFormat(target))
    build_converter_registry().resolve(key).convert(ConversionContext(key, source, output))

    reference = pdf_text(source)
    produced = docx_text(output) if target == "docx" else output.read_text(encoding="utf-8")

    row: dict = {
        "char_recall": round(char_recall(reference, produced), 4),
        "ordered_ngram_recall": round(ordered_ngram_recall(reference, produced), 4),
    }

    anchors = spec.get("anchors", [])
    if anchors:
        haystack = strip_whitespace(produced)
        missed = [a for a in anchors if strip_whitespace(a) not in haystack]
        row["anchor_hits"] = len(anchors) - len(missed)
        row["anchor_total"] = len(anchors)
        row["missed_anchors"] = missed

    # 公式符号计数：数学符号必须一字不差地转过去（内容丢失的直接证据）
    symbol_rows = {}
    for symbol in spec.get("formula_symbols", []):
        symbol_rows[symbol] = {
            "pdf": reference.count(symbol),
            "docx": produced.count(symbol),
        }
    if symbol_rows:
        row["formula_symbols"] = symbol_rows
        row["formula_symbol_mismatch"] = [
            symbol
            for symbol, counts in symbol_rows.items()
            if counts["pdf"] > 0 and counts["docx"] < counts["pdf"]
        ]
    if target == "docx":
        row["omml_math"] = omml_count(output)

    passed = True
    if "min_char_recall" in spec:
        passed = passed and row["char_recall"] >= float(spec["min_char_recall"])
    if "min_ordered_ngram_recall" in spec:
        passed = passed and row["ordered_ngram_recall"] >= float(spec["min_ordered_ngram_recall"])
    if anchors:
        passed = passed and not row["missed_anchors"]
    if row.get("formula_symbol_mismatch"):
        passed = False
    row["status"] = "ok" if passed else "fail"
    return row


def run() -> dict:
    truth = load_truth()
    if not truth:
        return {"status": "skipped", "reason": f"未找到真值文件 {TRUTH_FILE}"}
    results: dict[str, dict] = {}
    with tempfile.TemporaryDirectory(prefix="eval-real-fidelity-") as folder:
        workspace = Path(folder)
        for name, spec in truth.items():
            if not (SAMPLE_DIR / name).is_file():
                results[name] = {"status": "missing_sample"}
                continue
            results[name] = evaluate(name, spec, workspace)
    failed = [name for name, row in results.items() if row.get("status") == "fail"]
    return {
        "status": "failed" if failed else "ok",
        "failed": failed,
        "results": results,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    payload = run()
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if args.output is not None:
        args.output.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return 0 if payload.get("status") in {"ok", "skipped"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
