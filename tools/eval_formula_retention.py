"""公式保留率专项评测：PDF 文本层公式行 → DOCX 文本 / OMML。

背景：`eval_small_text.py` 已把图注 / 脚注 / 小字号按角色拆开统计，但公式没有单独
一列——整体字符召回看不出来「公式行被 overlap 丢掉」还是「保留成图片了」，更看不出
有多少变成可编辑的 OMML。

判定口径（保守，可复算）：

1. 公式行候选：无中日韩字符、≥2 字符的文本行，满足以下任一条件：
   - 行内数学字体（CM / LM Math / STIX / Symbol 等）字符占比 ≥ 35%；
   - 或 `looks_like_formula()` 命中（与转换侧同一套启发式）。
2. 行内容签名：只取字母数字并转小写；少于 4 个实义字符的签名太短，不参与统计。
3. 字符 bigram 覆盖率 ≥ 0.7 视为「保留」（文本或 OMML 均可）；
   同一行签名与某个 `m:oMath` 对象的文本 bigram 覆盖率 ≥ 0.7 视为「可编辑」。
4. 结果按样本输出公式行数、保留率、可编辑率、缺失与未转 OMML 的样例。

用法：

    py -3.12 -m tools.eval_formula_retention --only arxiv_math --max-pages 3
"""

from __future__ import annotations

import argparse
import json
import re
import tempfile
import time
import zipfile
from pathlib import Path

from convert_tool.infrastructure.analysis.formula import looks_like_formula

SAMPLE_DIR = Path("tests/测试文件")
MIN_SIGNATURE = 4
COVERAGE_THRESHOLD = 0.7
MATH_FONT_RATIO = 0.35

# TeX / 数学字体族：Computer Modern、Latin Modern Math、STIX、AMS、Adobe Symbol 等。
_MATH_FONT_HINTS = (
    "cmmi",
    "cmsy",
    "cmex",
    "cmbsy",
    "lmmath",
    "lmsy",
    "lmext",
    "stix",
    "math",
    "symbol",
    "mtmi",
    "mtsy",
    "mt extra",
    "msbm",
    "eufm",
    "sfim",
    "sfti",
    "txsy",
)

_OMML_BLOCK = re.compile(r"<m:oMath(?:\s[^>]*)?>(.*?)</m:oMath>", re.DOTALL)
_MATH_TEXT = re.compile(r"<m:t[^>]*>([^<]*)</m:t>")
_CONTENT_CHAR = re.compile(r"[0-9A-Za-z]")
_NO_CJK = re.compile(r"[\u4e00-\u9fff]")


def _pymupdf():
    from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

    return load_pymupdf()


def signature(text: str) -> str:
    """公式行内容签名：只保留 ASCII 字母数字并转小写。"""
    return "".join(_CONTENT_CHAR.findall(text)).lower()


def bigrams(text: str) -> set[str]:
    if len(text) < 2:
        return set()
    return {text[index : index + 2] for index in range(len(text) - 1)}


def bigram_coverage(needle: str, haystack_grams: set[str]) -> float:
    grams = bigrams(needle)
    if not grams:
        return 0.0
    return len(grams & haystack_grams) / len(grams)


def _math_font_ratio(spans: list[dict]) -> float:
    total = 0
    math_chars = 0
    for span in spans:
        text = str(span.get("text", "")).strip()
        if not text:
            continue
        total += len(text)
        font = str(span.get("font", "")).lower()
        if any(hint in font for hint in _MATH_FONT_HINTS):
            math_chars += len(text)
    return math_chars / total if total else 0.0


def is_formula_line(text: str, math_font_ratio: float) -> bool:
    """候选公式行：数学字体占比高，或复用转换侧 `looks_like_formula` 启发式。"""
    if len(text.strip()) < 2 or _NO_CJK.search(text):
        return False
    if math_font_ratio >= MATH_FONT_RATIO:
        return True
    return looks_like_formula(text)


def formula_lines(path: Path, max_pages: int | None = None) -> list[dict]:
    """从源 PDF 文本层提取疑似公式行（按页）。"""
    document = _pymupdf().open(str(path))
    lines: list[dict] = []
    try:
        for page_index, page in enumerate(document):
            if max_pages is not None and page_index >= max_pages:
                break
            for block in page.get_text("dict")["blocks"]:
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    spans = line.get("spans", [])
                    text = "".join(str(span.get("text", "")) for span in spans).strip()
                    if not is_formula_line(text, _math_font_ratio(spans)):
                        continue
                    sig = signature(text)
                    if len(sig) < MIN_SIGNATURE:
                        continue
                    lines.append({"page": page_index + 1, "text": text, "signature": sig})
    finally:
        document.close()
    return lines


def docx_formula_parts(path: Path) -> tuple[str, list[str]]:
    """返回 (DOCX 全文签名, 每个 OMML 对象的签名列表)。

    DOCX 全文包含 `w:t` 与 `m:t`，与 `eval_fidelity_baseline.docx_text` 同口径；
    OMML 对象逐个拆出，用于判断该公式是否真的变成可编辑公式而不是普通文本。
    """
    archive = zipfile.ZipFile(path)
    xml = archive.read("word/document.xml").decode("utf-8", errors="replace")
    archive.close()

    omml_signatures: list[str] = []
    for block in _OMML_BLOCK.findall(xml):
        text = "".join(_MATH_TEXT.findall(block))
        sig = signature(text)
        if sig:
            omml_signatures.append(sig)

    full_text = signature(re.sub(r"<[^>]+>", " ", xml))
    return full_text, omml_signatures


def evaluate(source: Path, workspace: Path, max_pages: int | None = None) -> dict:
    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.factory import build_converter_registry
    from tools.eval_layout_iou import clip_pdf_pages

    eval_source, original_pages = clip_pdf_pages(source, workspace, max_pages)
    lines = formula_lines(eval_source, max_pages)
    if not lines:
        return {
            "status": "skipped",
            "reason": "未检出疑似公式行",
            "original_pages": original_pages,
        }

    output = workspace / f"{eval_source.stem}.docx"
    started = time.perf_counter()
    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    build_converter_registry().resolve(key).convert(ConversionContext(key, eval_source, output))
    seconds = round(time.perf_counter() - started, 2)

    full_signature, omml_signatures = docx_formula_parts(output)
    full_grams = bigrams(full_signature)
    omml_grams = [bigrams(sig) for sig in omml_signatures]

    retained = 0
    editable = 0
    missing: list[dict] = []
    plain_only: list[dict] = []
    for line in lines:
        sig = line["signature"]
        coverage = bigram_coverage(sig, full_grams)
        if coverage < COVERAGE_THRESHOLD:
            missing.append(
                {"page": line["page"], "text": line["text"][:80], "coverage": round(coverage, 2)}
            )
            continue
        retained += 1
        best_omml = max((bigram_coverage(sig, grams) for grams in omml_grams), default=0.0)
        if best_omml >= COVERAGE_THRESHOLD:
            editable += 1
        else:
            plain_only.append(
                {
                    "page": line["page"],
                    "text": line["text"][:80],
                    "coverage": round(coverage, 2),
                    "omml_coverage": round(best_omml, 2),
                }
            )

    count = len(lines)
    return {
        "status": "ok",
        "original_pages": original_pages,
        "formula_lines": count,
        "retained": retained,
        "retention": round(retained / count, 4),
        "editable": editable,
        "editable_rate": round(editable / count, 4),
        "omml_objects": len(omml_signatures),
        "missed": len(missing),
        "missing_examples": missing[:10],
        "plain_only_examples": plain_only[:10],
        "seconds": seconds,
    }


def run(
    directory: Path,
    only: str | None,
    max_pages: int | None,
    output: Path | None = None,
) -> dict:
    files = sorted(directory.glob("*.pdf"))
    if only:
        files = [path for path in files if only in path.name]
    results: dict[str, dict] = {}
    with tempfile.TemporaryDirectory(prefix="eval-formula-") as folder:
        workspace = Path(folder)
        for path in files:
            try:
                row = evaluate(path, workspace, max_pages)
            except Exception as error:  # noqa: BLE001 - 评测工具要能跑完整批
                row = {"status": "error", "reason": f"{type(error).__name__}: {error}"}
            results[path.name] = row
            print(
                f"{path.name[:44]:<46} {row.get('status')} "
                f"公式行 {row.get('formula_lines', '-')} 保留 {row.get('retention', '-')} "
                f"可编辑 {row.get('editable_rate', '-')}",
                flush=True,
            )
            if output is not None:
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_text(
                    json.dumps({"samples": results}, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
    return {"samples": results}


def summarize(payload: dict) -> str:
    rows = [(name, row) for name, row in payload["samples"].items() if row.get("status") == "ok"]
    lines = [
        "| 样本 | 公式行 | 保留率 | 可编辑率 | OMML 对象 | 未保留 | 耗时 |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, row in rows:
        lines.append(
            f"| {name} | {row['formula_lines']} | {row['retention']} "
            f"| {row['editable_rate']} | {row['omml_objects']} "
            f"| {row['missed']} | {row['seconds']}s |"
        )
    total = sum(row["formula_lines"] for _, row in rows)
    retained = sum(row["retained"] for _, row in rows)
    editable = sum(row["editable"] for _, row in rows)
    if total:
        lines += [
            "",
            "| 汇总 | 公式行 | 保留率 | 可编辑率 |",
            "|---|---|---|---|",
            f"| {len(rows)} 份样本 | {total} | {retained / total:.4f} | {editable / total:.4f} |",
        ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=SAMPLE_DIR)
    parser.add_argument("--only", default=None)
    parser.add_argument("--max-pages", type=int, default=None)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--markdown", type=Path)
    args = parser.parse_args()
    payload = run(args.dir, args.only, args.max_pages, args.output)
    table = summarize(payload)
    print("\n" + table)
    if args.markdown is not None:
        args.markdown.parent.mkdir(parents=True, exist_ok=True)
        args.markdown.write_text(table + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
