"""公式保留率专项评测：PDF 文本层公式行 → DOCX 文本 / OMML。

背景：`eval_small_text.py` 已把图注 / 脚注 / 小字号按角色拆开统计，但公式没有单独
一列——整体字符召回看不出来「公式行被 overlap 丢掉」还是「保留成图片了」，更看不出
有多少变成可编辑的 OMML。

判定口径（保守，可复算）：

1. 公式行候选：无中日韩字符、≥2 字符的文本行，满足以下任一条件：
   - 行内数学字体（CM / LM Math / STIX / Symbol 等）字符占比 ≥ 35%；
   - 或 `looks_like_formula()` 命中（与转换侧同一套启发式）。
2. 候选再按转换侧的叙述词守卫分为两类：
   - **独立公式行（display）**：整行都是公式，不含英文叙述词；
   - **混排行内公式行（inline）**：英文正文中夹着行内数学片段；只用源 PDF 数学字体
     span 的签名字段参与可编辑判定，不要求整句变成一个 OMML。
3. 行内容签名：只取字母数字并转小写；少于 4 个实义字符的签名太短，不参与统计。
4. 字符 bigram 覆盖率 ≥ 0.7 视为「保留」（文本或 OMML 均可）。
   可编辑判定：独立公式行与单个 `m:oMath` 对象覆盖率 ≥ 0.7；混排行内公式行与全部
   `m:oMath` 文本 bigram 并集覆盖率 ≥ 0.7（允许一行拆成多个行内 OMML）。
   数学字体实义字符 < 4 的短行内片段（正文里单个变量）无法可靠复算，保守地按旧的
   整行单 OMML 判定且记入 `short_math_lines`，不计入补充的 `evaluable` 口径。
5. 输出两套互补口径：`formula_lines` 保留全部检出候选（与历史基线同分母）的保守
   可编辑率 `editable_rate`；`evaluable_lines` 只含可评估的独立/行内公式对象，给出
   `editable_evaluable_rate`、独立/行内拆分、缺失与未转 OMML 的样例。

用法：

    py -3.12 -m tools.eval_formula_retention --only arxiv_math --max-pages 3
"""

from __future__ import annotations

import argparse
import html
import json
import re
import tempfile
import time
import zipfile
from pathlib import Path

from convert_tool.infrastructure.analysis.formula import (
    MATH_FONT_HINTS,
    is_formula_line,
    math_font_ratio,
)
from convert_tool.infrastructure.converters.fidelity.docx_formula_fixed import (
    _FIXED_FORMULA_PROSE,
    _FIXED_FORMULA_SOURCE_PROSE,
)
from convert_tool.infrastructure.converters.fidelity.docx_formula_text import _looks_like_prose

SAMPLE_DIR = Path("tests/测试文件")
MIN_SIGNATURE = 4
COVERAGE_THRESHOLD = 0.7

_OMML_BLOCK = re.compile(r"<m:oMath(?:\s[^>]*)?>(.*?)</m:oMath>", re.DOTALL)
_MATH_TEXT = re.compile(r"<m:t[^>]*>([^<]*)</m:t>")
_CONTENT_CHAR = re.compile(r"[0-9A-Za-z]")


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
                    ratio = math_font_ratio(spans)
                    if not is_formula_line(text, ratio):
                        continue
                    sig = signature(text)
                    if len(sig) < MIN_SIGNATURE:
                        continue
                    mixed = bool(
                        _looks_like_prose(text)
                        or _FIXED_FORMULA_PROSE.search(text)
                        or _FIXED_FORMULA_SOURCE_PROSE.search(text)
                    )
                    math_text = "".join(
                        str(span.get("text", ""))
                        for span in spans
                        if any(
                            hint in str(span.get("font", "")).lower() for hint in MATH_FONT_HINTS
                        )
                    )
                    lines.append(
                        {
                            "page": page_index + 1,
                            "text": text,
                            "signature": sig,
                            "kind": "inline" if mixed else "display",
                            "math_signature": signature(math_text),
                        }
                    )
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
        # XML 会把 >/<& 序列化成 &gt;/&lt;/&amp;；直接取原文会把 gt/lt/amp
        # 当成公式字符，既可能让含不等号的公式因插入 gt 丢失相邻 bigram，
        # 也可能把普通 &gt; 误算成字母组合，需先还原实体再签名。
        text = "".join(html.unescape(value) for value in _MATH_TEXT.findall(block))
        sig = signature(text)
        if sig:
            omml_signatures.append(sig)

    plain = html.unescape(re.sub(r"<[^>]+>", " ", xml))
    full_text = signature(plain)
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
    omml_union = set().union(*omml_grams) if omml_grams else set()

    detected = len(lines)
    evaluable_lines = sum(
        1
        for line in lines
        if line["kind"] == "display" or len(line["math_signature"]) >= MIN_SIGNATURE
    )
    short_math_lines = detected - evaluable_lines

    retained = 0
    editable = 0
    evaluable_editable = 0
    missing: list[dict] = []
    plain_only: list[dict] = []
    short_examples: list[dict] = []
    buckets = {kind: {"lines": 0, "retained": 0, "editable": 0} for kind in ("display", "inline")}
    for line in lines:
        kind = line["kind"]
        sig = line["signature"]
        math_signature = line["math_signature"]
        evaluable = kind == "display" or len(math_signature) >= MIN_SIGNATURE
        coverage = bigram_coverage(sig, full_grams)
        if coverage < COVERAGE_THRESHOLD:
            missing.append(
                {
                    "page": line["page"],
                    "kind": kind,
                    "text": line["text"][:80],
                    "coverage": round(coverage, 2),
                }
            )
            continue
        retained += 1
        if evaluable:
            bucket = buckets[kind]
            bucket["lines"] += 1
            bucket["retained"] += 1
            if kind == "display":
                target = sig
                best_omml = max(
                    (bigram_coverage(target, grams) for grams in omml_grams), default=0.0
                )
            else:
                target = math_signature
                best_omml = bigram_coverage(target, omml_union)
        else:
            # 正文里单个变量等过短片段：不能可靠复算行内数学签名，保守沿用旧口径。
            target = sig
            best_omml = max((bigram_coverage(target, grams) for grams in omml_grams), default=0.0)
            if len(short_examples) < 5:
                short_examples.append(
                    {
                        "page": line["page"],
                        "text": line["text"][:80],
                        "math_signature": math_signature,
                        "omml_coverage": round(best_omml, 2),
                    }
                )
        if best_omml >= COVERAGE_THRESHOLD:
            editable += 1
            if evaluable:
                evaluable_editable += 1
                buckets[kind]["editable"] += 1
        else:
            plain_only.append(
                {
                    "page": line["page"],
                    "kind": kind,
                    "text": line["text"][:80],
                    "math_text": target,
                    "coverage": round(coverage, 2),
                    "omml_coverage": round(best_omml, 2),
                }
            )

    count = detected
    display = buckets["display"]
    inline = buckets["inline"]
    return {
        "status": "ok",
        "original_pages": original_pages,
        "formula_lines": count,
        "detected_lines": detected,
        "short_math_lines": short_math_lines,
        "retained": retained,
        "retention": round(retained / count, 4) if count else 0.0,
        "editable": editable,
        "editable_rate": round(editable / count, 4) if count else 0.0,
        "evaluable_lines": evaluable_lines,
        "evaluable_editable": evaluable_editable,
        "editable_evaluable_rate": round(evaluable_editable / evaluable_lines, 4)
        if evaluable_lines
        else 0.0,
        "display_lines": display["lines"],
        "display_editable": display["editable"],
        "display_editable_rate": round(display["editable"] / display["lines"], 4)
        if display["lines"]
        else 0.0,
        "inline_lines": inline["lines"],
        "inline_editable": inline["editable"],
        "inline_editable_rate": round(inline["editable"] / inline["lines"], 4)
        if inline["lines"]
        else 0.0,
        "omml_objects": len(omml_signatures),
        "missed": len(missing),
        "missing_examples": missing[:10],
        "plain_only_examples": plain_only[:10],
        "short_math_examples": short_examples,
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
        "| 样本 | 公式行 | 可评估 | 独立/行内 | 保留率 | 可编辑率 | 可评估可编辑率 | OMML 对象 | 未保留 | 耗时 |",
        "|---|---:|---:|---|---:|---:|---:|---:|---:|---:|",
    ]
    for name, row in rows:
        breakdown = (
            f"{row.get('display_editable_rate', 0):.4f} / {row.get('inline_editable_rate', 0):.4f}"
        )
        lines.append(
            f"| {name} | {row['formula_lines']} | {row.get('evaluable_lines', 0)} | {breakdown} "
            f"| {row['retention']} | {row['editable_rate']} "
            f"| {row.get('editable_evaluable_rate', 0):.4f} | {row['omml_objects']} "
            f"| {row['missed']} | {row['seconds']}s |"
        )
    total = sum(row["formula_lines"] for _, row in rows)
    evaluable = sum(row.get("evaluable_lines", 0) for _, row in rows)
    retained = sum(row["retained"] for _, row in rows)
    editable = sum(row["editable"] for _, row in rows)
    evaluable_editable = sum(row.get("evaluable_editable", 0) for _, row in rows)
    if total:
        lines += [
            "",
            "| 汇总 | 公式行 | 可评估 | 保留率 | 可编辑率 | 可评估可编辑率 |",
            "|---|---:|---:|---:|---:|---:|",
            f"| {len(rows)} 份样本 | {total} | {evaluable} | {retained / total:.4f} "
            f"| {editable / total:.4f} | {evaluable_editable / max(evaluable, 1):.4f} |",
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
