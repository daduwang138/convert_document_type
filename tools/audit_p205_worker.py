"""P2-05 审计单文件转换子进程：自动模式转换并记录上报的产物形态。"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import tempfile
import time
import traceback
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--src", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    src = Path(args.src)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    started = time.perf_counter()
    error = None
    reported = []
    try:
        from convert_tool.domain.value_objects import ConversionKey, FileFormat
        from convert_tool.infrastructure.converters.contracts import ConversionContext
        from convert_tool.infrastructure.converters.factory import build_converter_registry
        from convert_tool.infrastructure.converters.scanned_pdf import OcrEditableDocxFallback
        from convert_tool.infrastructure.converters.scanned_table import (
            OcrTableDocxFallback,
            has_box_recognition,
        )
        from convert_tool.infrastructure.ocr.factory import build_runtime_ocr_engine
        from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage

        storage = LocalFileStorage(Path(tempfile.mkdtemp(prefix="audit-p205-storage-")))
        engine = build_runtime_ocr_engine(storage=storage)
        fallback = (
            OcrTableDocxFallback(engine)
            if has_box_recognition(engine)
            else OcrEditableDocxFallback(engine, storage)
        )
        registry = build_converter_registry(scanned_fallback=fallback, ocr_engine=engine)
        key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
        converter = registry.resolve(key)
        context = ConversionContext(
            key,
            src,
            out,
            report_artifact=reported.append,
        )
        converter.convert(context)
    except Exception as exc:  # noqa: BLE001 - 审计需要捕获任何异常
        error = f"{type(exc).__name__}: {exc}"
        traceback.print_exc()
    elapsed = round(time.perf_counter() - started, 2)
    ok = error is None and out.is_file() and out.stat().st_size > 0
    payload = {
        "ok": ok,
        "error": error,
        "elapsed_sec": elapsed,
        "bytes": out.stat().st_size if out.is_file() else 0,
        "artifact": dataclasses.asdict(reported[-1]) if reported else None,
    }
    out.with_suffix(out.suffix + ".result.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps(payload, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
