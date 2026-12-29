"""Word 产物结构评测：PDF→Word 的输出里有多少内容可以重新排版。

行位置分衡量的是文字落点；文本框按原坐标摆放时这个分数天然接近满分，说明不了
可编辑性。本工具直接解析 DOCX，统计正文段落、表格、文本框、标题样式、列表、
公式与图片，并计算「可编辑块占比」= 不在文本框内的文字段落 ÷ 全部文字段落。

    py -3.12 -m tools.eval_docx_structure --write               # 公开语料，默认取前 20 页
    py -3.12 -m tools.eval_docx_structure --docx 输出.docx      # 只统计一份现成产物
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import time
import zipfile
from collections import Counter
from datetime import date
from pathlib import Path
from xml.etree.ElementTree import iterparse

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "tools" / "public_corpus.json"
SAMPLES = ROOT / "tests" / "公开样本"
BASELINE_JSON = ROOT / "docs" / "baselines" / "docx_structure.json"
BASELINE_MD = ROOT / "docs" / "baselines" / "docx_structure.md"
DEFAULT_MAX_PAGES = 20
DEFAULT_TIMEOUT_SEC = 300

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"

#: 产物形态：正文全部可重排 / 部分定位 / 文字全部在文本框里 / 只有图片 / 没有文字。
OUTPUT_KINDS = ("reflow", "mixed", "fixed", "raster", "empty")
KIND_LABELS = {
    "reflow": "可重排",
    "mixed": "部分定位",
    "fixed": "保留原版式",
    "raster": "整页图片",
    "empty": "无文字",
}


def inspect_docx(path: Path) -> dict:
    """流式解析 document.xml 统计产物结构；大文档也不会把整份 XML 读进内存。

    表格单元格里的段落算作正文：它们随表格一起重新排版。只统计有文字的段落，
    保留原版式每页留的 1 磅占位空段不计入。
    """
    counts = {
        "body_paragraphs": 0,
        "textbox_paragraphs": 0,
        "textboxes": 0,
        "tables": 0,
        "table_rows": 0,
        "list_items": 0,
        "omml": 0,
        "chars": 0,
    }
    styles: Counter[str] = Counter()
    # 每个尚未闭合的段落记录两项：是否有文字、是否为列表项。
    paragraph_flags: list[list[bool]] = []
    textbox_depth = 0
    depth = 0

    with zipfile.ZipFile(path) as archive:
        images = sum(1 for name in archive.namelist() if name.startswith("word/media/"))
        with archive.open("word/document.xml") as stream:
            for event, elem in iterparse(stream, events=("start", "end")):
                tag = elem.tag
                if event == "start":
                    depth += 1
                    if tag == _W + "txbxContent":
                        counts["textboxes"] += 1
                        textbox_depth += 1
                    elif tag == _W + "p":
                        paragraph_flags.append([False, False])
                    elif tag == _W + "tbl":
                        counts["tables"] += 1
                    elif tag == _W + "tr":
                        counts["table_rows"] += 1
                    elif tag == _W + "pStyle":
                        name = elem.get(_W + "val", "")
                        styles[name] += 1
                        # 列表可以只靠段落样式实现，段落里不一定带编号属性。
                        if name.startswith("List") and paragraph_flags:
                            paragraph_flags[-1][1] = True
                    elif tag == _W + "numPr":
                        if paragraph_flags:
                            paragraph_flags[-1][1] = True
                    elif tag == _M + "oMath":
                        counts["omml"] += 1
                    continue

                if tag in (_W + "t", _M + "t"):
                    value = elem.text or ""
                    if value.strip():
                        counts["chars"] += len(value)
                        if paragraph_flags:
                            paragraph_flags[-1][0] = True
                elif tag == _W + "txbxContent":
                    textbox_depth -= 1
                elif tag == _W + "p" and paragraph_flags:
                    has_text, is_list = paragraph_flags.pop()
                    if has_text:
                        key = "textbox_paragraphs" if textbox_depth else "body_paragraphs"
                        counts[key] += 1
                    if is_list:
                        counts["list_items"] += 1
                depth -= 1
                # 只保留 body 的直接子节点之前的部分：段落和表格处理完立即释放，
                # 否则近千页文档的 XML 会整体留在内存里。
                if depth == 2:
                    elem.clear()

    text_paragraphs = counts["body_paragraphs"] + counts["textbox_paragraphs"]
    heading_paragraphs = sum(
        number
        for name, number in styles.items()
        if name.lower().startswith("heading") or name.startswith("标题")
    )
    result = dict(counts)
    result.update(
        {
            "images": images,
            "styles": dict(sorted(styles.items())),
            "heading_paragraphs": heading_paragraphs,
            "editable_ratio": (
                counts["body_paragraphs"] / text_paragraphs if text_paragraphs else None
            ),
            "kind": classify(counts, images),
        }
    )
    return result


def classify(counts: dict, images: int = 0) -> str:
    """按文字所在的位置判断产物形态。"""
    if counts["chars"] == 0:
        return "raster" if images else "empty"
    if counts["textboxes"] == 0:
        return "reflow"
    if counts["body_paragraphs"] == 0:
        return "fixed"
    return "mixed"


def summarize(samples: dict[str, dict]) -> dict:
    ok = [row for row in samples.values() if row.get("status") == "ok"]
    kinds = Counter(row.get("kind", "empty") for row in ok)
    ratios = [row["editable_ratio"] for row in ok if row.get("editable_ratio") is not None]
    total_keys = ("tables", "textboxes", "heading_paragraphs", "list_items", "omml")
    return {
        "documents": len(samples),
        "ok": len(ok),
        "failed": len(samples) - len(ok),
        "kinds": {kind: kinds.get(kind, 0) for kind in OUTPUT_KINDS},
        "editable_document_rate": kinds.get("reflow", 0) / len(ok) if ok else 0.0,
        "mean_editable_ratio": sum(ratios) / len(ratios) if ratios else 0.0,
        **{key: sum(int(row.get(key, 0)) for row in ok) for key in total_keys},
    }


def _convert(pdf: Path, out: Path, layout: str | None) -> None:
    """按生产环境的接法执行一次转换（含扫描件 OCR 回退）。"""
    from convert_tool.domain.value_objects import ConversionKey, FileFormat, LayoutMode
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.factory import build_converter_registry
    from convert_tool.infrastructure.converters.scanned_pdf import OcrEditableDocxFallback
    from convert_tool.infrastructure.converters.scanned_table import (
        OcrTableDocxFallback,
        has_box_recognition,
    )
    from convert_tool.infrastructure.ocr.factory import build_runtime_ocr_engine
    from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage

    with tempfile.TemporaryDirectory(prefix="docx-structure-") as folder:
        storage = LocalFileStorage(Path(folder))
        engine = build_runtime_ocr_engine(storage=storage)
        fallback = (
            OcrTableDocxFallback(engine)
            if has_box_recognition(engine)
            else OcrEditableDocxFallback(engine, storage)
        )
        registry = build_converter_registry(scanned_fallback=fallback, ocr_engine=engine)
        key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
        mode = LayoutMode(layout) if layout else None
        registry.resolve(key).convert(ConversionContext(key, pdf, out, layout=mode))


def _clip(source: Path, target: Path, max_pages: int) -> int:
    import pymupdf

    with pymupdf.open(str(source)) as document, pymupdf.open() as clipped:
        for index in range(min(max_pages, document.page_count)):
            clipped.insert_pdf(document, from_page=index, to_page=index)
        clipped.save(str(target))
        return clipped.page_count


def _run_worker(pdf: Path, out: Path, layout: str | None, timeout: int) -> tuple[bool, float, str]:
    command = [sys.executable, "-m", "tools.eval_docx_structure", "--worker", str(pdf), str(out)]
    if layout:
        command += ["--layout", layout]
    began = time.perf_counter()
    try:
        completed = subprocess.run(
            command, cwd=ROOT, timeout=timeout, capture_output=True, text=True, check=False
        )
    except subprocess.TimeoutExpired:
        return False, time.perf_counter() - began, f"超时（{timeout} 秒）"
    elapsed = time.perf_counter() - began
    if completed.returncode != 0 or not out.is_file():
        tail = (completed.stderr or "").strip().splitlines()[-1:] or ["转换失败"]
        return False, elapsed, tail[0][:200]
    return True, elapsed, ""


def evaluate_corpus(layout: str | None, max_pages: int, timeout: int, resume: bool) -> dict:
    """逐份转换公开语料并统计产物结构；`resume` 时沿用同一配置下已有的结果。"""
    documents = json.loads(MANIFEST.read_text(encoding="utf-8")).get("documents", [])
    samples: dict[str, dict] = {}
    previous = {}
    if resume and BASELINE_JSON.is_file():
        old = json.loads(BASELINE_JSON.read_text(encoding="utf-8"))
        if old.get("layout") == (layout or "auto") and old.get("max_pages") == max_pages:
            previous = old.get("samples", {})
    with tempfile.TemporaryDirectory(prefix="docx-structure-corpus-") as folder:
        work = Path(folder)
        for index, item in enumerate(documents, start=1):
            name = item["name"]
            if name in previous:
                samples[name] = previous[name]
                continue
            source = SAMPLES / name
            if not source.is_file():
                samples[name] = {"status": "error", "error": "缺少样本文件"}
                continue
            clip = work / f"clip_{index:03d}.pdf"
            pages = _clip(source, clip, max_pages)
            out = work / f"out_{index:03d}.docx"
            ok, seconds, error = _run_worker(clip, out, layout, timeout)
            row = {
                "category": item.get("category", ""),
                "pages": pages,
                "seconds": round(seconds, 1),
            }
            if ok:
                row.update(inspect_docx(out))
                row["status"] = "ok"
            else:
                row.update({"status": "error", "error": error})
            samples[name] = row
            print(
                f"[{index}/{len(documents)}] {name}: {row['status']}"
                f"{' ' + row.get('kind', '') if ok else ' ' + error} {seconds:.1f}s",
                flush=True,
            )
            out.unlink(missing_ok=True)
    payload = {
        "generated": date.today().isoformat(),
        "layout": layout or "auto",
        "max_pages": max_pages,
        "summary": summarize(samples),
        "samples": samples,
    }
    return payload


def render_markdown(payload: dict) -> str:
    summary = payload["summary"]
    kinds = summary["kinds"]
    rows = [
        "# Word 产物结构基线",
        "",
        f"- 评测模式：{'自动' if payload['layout'] == 'auto' else payload['layout']}",
        f"- 评测样本：{summary['documents']} 份（成功 {summary['ok']} 份），每份取前 {payload['max_pages']} 页",
        f"- 整份可重排的文档占比：**{summary['editable_document_rate']:.4f}**"
        "（产物中没有文本框的文档 ÷ 成功的文档）",
        f"- 平均可编辑块占比：**{summary['mean_editable_ratio']:.4f}**"
        "（不在文本框内的文字段落 ÷ 全部文字段落）",
        "- 产物形态："
        + " / ".join(f"{KIND_LABELS[kind]} {kinds.get(kind, 0)}" for kind in OUTPUT_KINDS),
        f"- Word 表格总数 {summary['tables']}，文本框总数 {summary['textboxes']}，"
        f"标题样式段落 {summary['heading_paragraphs']}，列表项 {summary['list_items']}，"
        f"公式对象 {summary['omml']}",
        "",
        "行位置分衡量文字落点，文本框按原坐标摆放时接近满分，不能说明可编辑性；"
        "本基线直接统计产物结构，作为行位置分的补充。",
        "",
        "| 样本 | 状态 | 形态 | 可编辑块占比 | 正文段落 | 文本框段落 | 表格 | 标题样式 | 列表项 | 耗时 |",
        "|---|---|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, row in sorted(payload["samples"].items()):
        if row.get("status") != "ok":
            rows.append(f"| {name} | 失败 | — | — | — | — | — | — | — | — |")
            continue
        ratio = row.get("editable_ratio")
        ratio_cell = f"{ratio:.4f}" if ratio is not None else "—"
        rows.append(
            f"| {name} | ok | {KIND_LABELS.get(row['kind'], row['kind'])} | {ratio_cell} | "
            f"{row['body_paragraphs']} | {row['textbox_paragraphs']} | {row['tables']} | "
            f"{row['heading_paragraphs']} | {row['list_items']} | {row['seconds']}s |"
        )
    return "\n".join(rows) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="评测公开语料并写入基线")
    parser.add_argument("--docx", type=Path, help="只统计这一份现成的 Word 产物")
    parser.add_argument("--layout", choices=["auto", "flow", "fixed"], default="auto")
    parser.add_argument("--max-pages", type=int, default=DEFAULT_MAX_PAGES)
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT_SEC)
    parser.add_argument("--fresh", action="store_true", help="不沿用已有基线中的结果，全部重新转换")
    parser.add_argument("--worker", nargs=2, metavar=("PDF", "DOCX"), help=argparse.SUPPRESS)
    args = parser.parse_args(argv)

    if args.worker:
        layout = None if args.layout == "auto" else args.layout
        _convert(Path(args.worker[0]), Path(args.worker[1]), layout)
        return 0
    if args.docx:
        print(json.dumps(inspect_docx(args.docx), ensure_ascii=False, indent=2))
        return 0
    if not args.write:
        parser.print_help()
        return 2

    payload = evaluate_corpus(
        None if args.layout == "auto" else args.layout,
        args.max_pages,
        args.timeout,
        resume=not args.fresh,
    )
    BASELINE_JSON.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    BASELINE_MD.write_text(render_markdown(payload), encoding="utf-8")
    summary = payload["summary"]
    print(
        f"已写入 {BASELINE_JSON.name}：{summary['ok']}/{summary['documents']} 份成功，"
        f"整份可重排 {summary['kinds'].get('reflow', 0)} 份，"
        f"平均可编辑块占比 {summary['mean_editable_ratio']:.4f}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
