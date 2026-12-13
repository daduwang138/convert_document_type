"""小字号元素（图注、脚注、表注）保真评测。

问题背景：全量基线里英文论文的字符召回 0.90–0.95，肉眼对比发现丢的多是
「Figure 3: ...」这类图注、以及页脚的小字注释。字符召回按全文统计看不出
是哪一类元素丢的，这个工具按**字号 + 位置 + 文本模式**把元素分类，分别统计。

    py -3.12 -m tools.eval_small_text --only arxiv
    py -3.12 -m tools.eval_small_text --dir "tests/测试文件" --output docs/baselines/small_text.json

口径：
- 正文字号 = 全部字符的中位字号；
- 小字号 = < 0.85 × 正文字号；
- 图注/表注 = 文本以 Fig./Figure/Table/图/表 + 编号开头；
- 脚注 = 页面下 12% 区域内的小字号文本（或「数字 + 空格」开头的页脚）；
- 每个元素的字符召回 = 该元素实义字符在产物 DOCX 中出现的比例。
"""

from __future__ import annotations

import argparse
import json
import re
import tempfile
import time
from collections import defaultdict
from pathlib import Path

SAMPLE_DIR = Path("tests/测试文件")

_CAPTION = re.compile(
    r"^\s*(?:fig(?:ure)?\.?|table|图|表)\s*[0-9一二三四五六七八九十]", re.IGNORECASE
)
_FOOTNOTE_START = re.compile(r"^\s*\d{1,2}\s+\S")


def content_chars(text: str) -> str:
    return "".join(
        char
        for char in text
        if char.isdigit() or ("a" <= char.lower() <= "z") or "\u4e00" <= char <= "\u9fff"
    )


def classify_span(text: str, size: float, body_size: float, y0: float, height: float) -> str:
    if _CAPTION.match(text):
        return "图注表注"
    if y0 > height * 0.88 and (size < body_size * 0.95 or _FOOTNOTE_START.match(text)):
        return "脚注"
    if size < body_size * 0.85:
        return "小字号"
    if size > body_size * 1.15:
        return "标题"
    return "正文"


def spans_of(path: Path) -> tuple[list[tuple[str, float, float, float]], float]:
    """返回 (spans, 页高)。span = (文本, 字号, y0, 页面高度)。"""
    import pymupdf

    document = pymupdf.open(str(path))
    collected: list[tuple[str, float, float, float]] = []
    try:
        for page in document:
            height = page.rect.height
            data = page.get_text("dict")
            for block in data.get("blocks", []):
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    for span in line.get("spans", []):
                        text = span.get("text", "")
                        if not text.strip():
                            continue
                        collected.append(
                            (text, float(span.get("size", 0)), span["bbox"][1], height)
                        )
    finally:
        document.close()
    return collected, height


def evaluate(path: Path, workspace: Path) -> dict:
    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.factory import build_converter_registry
    from tools.eval_fidelity_baseline import docx_text

    spans, _ = spans_of(path)
    weights: dict[float, int] = defaultdict(int)
    for text, size, _, _ in spans:
        weights[round(size, 1)] += len(content_chars(text))
    if not weights:
        return {"status": "skipped", "reason": "无文本层"}
    body_size = max(weights.items(), key=lambda item: item[1])[0]

    output = workspace / f"{path.stem}.docx"
    started = time.perf_counter()
    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    build_converter_registry().resolve(key).convert(ConversionContext(key, path, output))
    produced = "".join(content_chars(docx_text(output)))
    seconds = round(time.perf_counter() - started, 2)

    buckets: dict[str, dict] = defaultdict(lambda: {"chars": 0, "hit": 0, "spans": 0, "missing": 0})
    for text, size, y0, height in spans:
        piece = content_chars(text)
        if not piece:
            continue
        role = classify_span(text, size, body_size, y0, height)
        # 逐元素判定：整段文字必须在产物里出现，避免「同样的字出现在别处」
        # 被算成没丢（bag-of-chars 口径会把整段丢失掩盖掉）。
        # 连字符断行的行尾（``...object-level re-`` + 下一行 ``proaches``）在
        # 产物里被拼成 ``reproaches``，行尾片段必然匹配不上，比较时去掉。
        candidate = piece[:-2] if text.rstrip().endswith("-") and len(piece) > 3 else piece
        found = candidate in produced or piece in produced
        buckets[role]["chars"] += len(piece)
        buckets[role]["spans"] += 1
        if found:
            buckets[role]["hit"] += len(piece)
        else:
            buckets[role]["missing"] += 1

    rows = {}
    for role, data in buckets.items():
        rows[role] = {
            "chars": data["chars"],
            "spans": data["spans"],
            "missing_spans": data["missing"],
            "recall": round(data["hit"] / data["chars"], 4) if data["chars"] else None,
        }
    return {"status": "ok", "body_size": body_size, "seconds": seconds, "roles": rows}


def run(directory: Path, only: str | None, output: Path | None, exclude: str | None = None) -> dict:
    files = sorted(directory.glob("*.pdf"))
    if only:
        files = [path for path in files if only in path.name]
    if exclude:
        files = [path for path in files if exclude not in path.name]
    results: dict[str, dict] = {}
    with tempfile.TemporaryDirectory(prefix="eval-small-") as folder:
        workspace = Path(folder)
        for path in files:
            try:
                row = evaluate(path, workspace)
            except Exception as error:  # noqa: BLE001
                row = {"status": "error", "reason": f"{type(error).__name__}: {error}"}
            results[path.name] = row
            print(f"{path.name[:44]:<46} {row.get('status')}", flush=True)
            if output is not None:
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_text(
                    json.dumps({"samples": results}, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
    return {"samples": results}


def summarize(payload: dict) -> str:
    totals: dict[str, dict] = defaultdict(lambda: {"chars": 0, "hit": 0})
    lines = [
        "| 样本 | 正文号 | 正文 | 小字号 | 图注表注 | 脚注 | 标题 |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, row in payload["samples"].items():
        if row.get("status") != "ok":
            lines.append(f"| {name} | - | - | - | - | - | - |")
            continue
        roles = row["roles"]
        cells = []
        for role in ("正文", "小字号", "图注表注", "脚注", "标题"):
            data = roles.get(role)
            cells.append(f"{data['recall']}" if data else "-")
            if data:
                totals[role]["chars"] += data["chars"]
                totals[role]["hit"] += round(data["recall"] * data["chars"])
        lines.append(f"| {name} | {row['body_size']} | " + " | ".join(cells) + " |")
    lines += ["", "| 角色 | 字符数 | 加权召回 |", "|---|---|---|"]
    for role in ("正文", "小字号", "图注表注", "脚注", "标题"):
        data = totals.get(role)
        if not data:
            continue
        lines.append(f"| {role} | {data['chars']} | {data['hit'] / data['chars']:.4f} |")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=SAMPLE_DIR)
    parser.add_argument("--only", default=None)
    parser.add_argument("--exclude", default=None)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--markdown", type=Path)
    args = parser.parse_args()
    payload = run(args.dir, args.only, args.output, args.exclude)
    table = summarize(payload)
    print("\n" + table)
    if args.markdown is not None:
        args.markdown.parent.mkdir(parents=True, exist_ok=True)
        args.markdown.write_text(table + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
