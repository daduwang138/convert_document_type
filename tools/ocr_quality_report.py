"""OCR 质量体检：逐行输出置信度，列出低于阈值的行供人工复核。

用途：扫描件/拍照件的 OCR 结果没有「绝对正确」保证，本工具把模型自评的
置信度摊开，让「哪些行拿不准」可见。注意置信度不是正确性证明——高置信度
仍可能内容错、整行也可能漏识，证件号/金额/日期务必对照原件核对。

用法（项目统一 Python 3.12）：

    py -3.12 -m tools.ocr_quality_report 扫描件.pdf
    py -3.12 -m tools.ocr_quality_report 拍照.jpg --threshold 0.95 --annotate out.txt
    py -3.12 -m tools.ocr_quality_report 目录/*.pdf --json report.json
"""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

from convert_tool.infrastructure.ocr.factory import build_runtime_ocr_engine
from convert_tool.infrastructure.ocr.quality import (
    DEFAULT_THRESHOLD,
    annotate_lines,
    assess,
    format_report,
)
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage


def _engine(storage: LocalFileStorage):
    return build_runtime_ocr_engine(storage=storage)


def _ocr(path: Path, storage: LocalFileStorage):
    engine = _engine(storage)
    with path.open("rb") as stream:
        document = storage.store_upload(path.name, stream)
    try:
        return engine.recognize(document)
    finally:
        storage.discard(document)


def _plain_text(pages) -> str:
    return "\n\n".join("\n".join(line for line in page.lines if line.strip()) for page in pages)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", nargs="+", type=Path, help="PDF 或图片路径")
    parser.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    parser.add_argument("--annotate", type=Path, help="把带复核标记的文本另存到此路径")
    parser.add_argument("--json", type=Path, help="把结构化报告写入 JSON")
    args = parser.parse_args()

    storage = LocalFileStorage(Path(tempfile.mkdtemp(prefix="ocr-quality-")))
    summary: list[dict] = []
    for path in args.inputs:
        if not path.is_file():
            print(f"跳过（不存在）：{path}")
            continue
        pages = _ocr(path, storage)
        report = assess(pages, args.threshold)
        print(format_report(report, path.name))
        print()
        summary.append(
            {
                "source": path.name,
                "total_lines": report.total_lines,
                "low_count": report.low_count,
                "low_ratio": round(report.low_ratio, 4),
                "average": round(report.average, 4),
                "minimum": round(report.minimum, 4),
                "low_lines": [
                    {"page": line.page, "confidence": round(line.confidence, 4), "text": line.text}
                    for line in report.low_lines
                ],
            }
        )
        if args.annotate is not None and len(args.inputs) == 1:
            args.annotate.write_text(annotate_lines(_plain_text(pages), report), encoding="utf-8")

    if args.json is not None:
        payload = {"threshold": args.threshold, "files": summary}
        args.json.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
