"""真实样本评测：对 tests/测试文件/ 下的 PDF 跑核心链路，输出聚合指标。

隐私约束：身份证等敏感样本只输出页数、字符数、成功率等聚合数据，
不打印任何正文 / OCR 识别文本。

用法：py -3.12 -m tools.eval_real_samples
"""

from __future__ import annotations

import argparse
import json
import re
import tempfile
from pathlib import Path

import pymupdf

from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.factory import build_converter_registry

SAMPLE_DIR = Path("tests/测试文件")
SENSITIVE = {"身份证-反面-扫描.pdf"}
TARGETS = ("docx", "md", "txt")
# 目录点线（"标题……页码"）是排版填充符，不是正文内容。
_LEADERS = re.compile(r"[.．…\s]{3,}")


def effective_chars(text: str) -> int:
    """有效文本字符数：排除目录点线与多余空白。"""
    return len(_LEADERS.sub("", text).strip())


_REGISTRY = None


def registry():
    """与组合根一致地装配 OCR 回退，扫描件走真实回退链路（单例复用）。"""
    global _REGISTRY
    if _REGISTRY is not None:
        return _REGISTRY
    from convert_tool.infrastructure.converters.scanned_pdf import OcrEditableDocxFallback
    from convert_tool.infrastructure.converters.scanned_table import (
        OcrTableDocxFallback,
        has_box_recognition,
    )
    from convert_tool.infrastructure.ocr.factory import build_runtime_ocr_engine
    from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage

    storage = LocalFileStorage(Path(tempfile.mkdtemp(prefix="eval-real-storage-")))
    engine = build_runtime_ocr_engine(storage=storage)
    fallback = (
        OcrTableDocxFallback(engine, zoom=2.0)
        if has_box_recognition(engine)
        else OcrEditableDocxFallback(engine, storage)
    )
    _REGISTRY = build_converter_registry(scanned_fallback=fallback)
    return _REGISTRY


def source_profile(path: Path) -> dict:
    document = pymupdf.open(str(path))
    try:
        pages = document.page_count
        text_chars = effective_chars("".join(page.get_text("text") for page in document))
        images = sum(len(page.get_images(full=True)) for page in document)
    finally:
        document.close()
    if text_chars == 0:
        kind = "scanned"
    elif text_chars < 20 * pages and images >= pages / 2:
        kind = "mixed"  # 少量文本 + 大量图片页（如文本目录 + 图片正文）
    else:
        kind = "text"
    return {
        "pages": pages,
        "text_chars": text_chars,
        "images": images,
        "kind": kind,
        "scanned": kind == "scanned",
    }


def run_one(path: Path, workdir: Path) -> dict:
    profile = source_profile(path)
    row: dict = {"name": path.name, "profile": profile, "conversions": {}}
    for target in TARGETS:
        key = ConversionKey(FileFormat("pdf"), FileFormat(target))
        capability = registry().find(key)
        if not capability.available:
            row["conversions"][target] = {"status": "unavailable", "reason": capability.reason}
            continue
        output = workdir / f"{path.stem}.{target}"
        try:
            registry().resolve(key).convert(ConversionContext(key, path, output))
        except Exception as error:  # 真实样本要如实记录失败，不吞掉
            error_row = {
                "status": "error",
                "error_type": type(error).__name__,
            }
            # 敏感样本连错误文案都不输出，避免异常信息夹带识别片段。
            if path.name not in SENSITIVE:
                error_row["error_message"] = str(error)[:300]
            row["conversions"][target] = error_row
            continue

        if target == "docx":
            from docx import Document

            document = Document(str(output))
            # 用 XML 的全部 w:t 节点统计，避免段落与表格重复计数。
            from docx.oxml.ns import qn

            chars = effective_chars(
                "".join(
                    node.text or "" for node in document.element.body.findall(".//" + qn("w:t"))
                )
            )
            row["conversions"][target] = {
                "status": "ok",
                "size_kb": round(output.stat().st_size / 1024),
                "text_chars": chars,
                "tables": len(document.tables),
                "images": len(document.inline_shapes),
            }
        else:
            text = output.read_text(encoding="utf-8", errors="replace")
            row["conversions"][target] = {
                "status": "ok",
                "size_kb": round(output.stat().st_size / 1024),
                "text_chars": effective_chars(text),
            }
    return row


def run() -> list[dict]:
    samples = sorted(SAMPLE_DIR.glob("*.pdf"))
    if not samples:
        return []
    with tempfile.TemporaryDirectory(prefix="eval-real-") as temp:
        workdir = Path(temp)
        return [run_one(path, workdir) for path in samples]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    rows = run()
    payload = {
        "tool": "eval_real_samples",
        "privacy": "敏感样本仅输出聚合指标，不输出正文/OCR 文本",
        "samples": len(rows),
        "results": rows,
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    print(text)
    if args.output is not None:
        args.output.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
