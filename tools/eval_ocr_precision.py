"""OCR 精度门禁：真实样本逐字比对，锁住「手写/红章件不失准」。

真值来自人工逐字转录，存放在 `tests/测试文件/ground_truth.json`（含个人信息，
该目录已 gitignore，不入库）。真值文件缺失时本工具跳过而非失败。

用法：

    py -3.12 -m tools.eval_ocr_precision
    py -3.12 -m tools.eval_ocr_precision --output report.json
"""

from __future__ import annotations

import argparse
import difflib
import json
import tempfile
from pathlib import Path

from convert_tool.infrastructure.ocr.factory import build_runtime_ocr_engine
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage

SAMPLE_DIR = Path("tests/测试文件")
TRUTH_FILE = SAMPLE_DIR / "ground_truth.json"


def load_truth() -> dict:
    if not TRUTH_FILE.is_file():
        return {}
    payload = json.loads(TRUTH_FILE.read_text(encoding="utf-8"))
    return payload.get("samples", {})


def normalize(text: str) -> str:
    """去掉空白后比对：换行与空格属排版差异，不算识别错误。"""
    return "".join(ch for ch in text if not ch.isspace())


def recognize(path: Path, storage: LocalFileStorage):
    import io

    engine = build_runtime_ocr_engine(storage=storage)
    document = storage.store_upload(path.name, io.BytesIO(path.read_bytes()))
    try:
        pages = engine.recognize(document)
    finally:
        storage.discard(document)
    return "".join(line for page in pages for line in page.lines if line.strip())


def compare(truth: str, actual: str) -> dict:
    expected = normalize(truth)
    got = normalize(actual)
    matcher = difflib.SequenceMatcher(a=expected, b=got, autojunk=False)
    matched = sum(i2 - i1 for tag, i1, i2, _, _ in matcher.get_opcodes() if tag == "equal")
    error_rate = (len(expected) - matched) / len(expected) if expected else 0.0
    diffs = [
        {"op": tag, "expected": expected[i1:i2], "actual": got[j1:j2]}
        for tag, i1, i2, j1, j2 in matcher.get_opcodes()
        if tag != "equal"
    ]
    return {
        "error_rate": round(error_rate, 6),
        "similarity": round(matcher.ratio(), 6),
        "expected_chars": len(expected),
        "actual_chars": len(got),
        "diffs": diffs,
    }


def check_anchors(anchors: list[str], actual: str) -> dict:
    """锚点模式：长文档不做逐字真值，改为验证关键片段是否被识别到。"""
    haystack = normalize(actual)
    hits = [anchor for anchor in anchors if normalize(anchor) in haystack]
    missed = [anchor for anchor in anchors if normalize(anchor) not in haystack]
    return {
        "anchor_hits": len(hits),
        "anchor_total": len(anchors),
        "anchor_ratio": round(len(hits) / len(anchors), 6) if anchors else 1.0,
        "missed_anchors": missed,
    }


def run() -> dict:
    truth = load_truth()
    if not truth:
        return {"status": "skipped", "reason": f"未找到真值文件 {TRUTH_FILE}"}
    storage = LocalFileStorage(Path(tempfile.mkdtemp(prefix="eval-ocr-precision-")))
    results: dict[str, dict] = {}
    for name, spec in truth.items():
        source = SAMPLE_DIR / name
        if not source.is_file():
            results[name] = {"status": "missing_sample"}
            continue
        actual = recognize(source, storage)
        row: dict = {}
        passed = True
        if "text" in spec:
            metrics = compare(spec["text"], actual)
            limit = float(spec.get("max_error_rate", 0.01))
            row.update(metrics)
            row["limit"] = limit
            passed = passed and metrics["error_rate"] <= limit
        if spec.get("anchors"):
            anchors = check_anchors(list(spec["anchors"]), actual)
            min_ratio = float(spec.get("min_anchor_ratio", 1.0))
            anchors["min_anchor_ratio"] = min_ratio
            row.update(anchors)
            passed = passed and anchors["anchor_ratio"] >= min_ratio
        if not row:
            results[name] = {"status": "no_criteria"}
            continue
        row["status"] = "ok" if passed else "fail"
        results[name] = row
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
