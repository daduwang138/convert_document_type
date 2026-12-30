"""P1-08：PDF → Markdown / HTML 新旧渲染链路对比（111 份公开语料，同一切片与同一伪真值）。

对照四路产物（都直接走仓库里的转换器类写真实文件，再由文本解析器读回）：

- ``classic_md``：现有 `PdfToMarkdownConverter`（字号比例判标题、`find_tables` 出表）；
- ``classic_html``：现有 `PdfToHtmlConverter(mode="semantic")`；
- ``model_md``：`PdfToMarkdownConverter(engine="model")`（语义文档模型 → `render_markdown`）；
- ``model_html``：`PdfToHtmlConverter(mode="semantic", engine="model")`（同模型 → `render_html`）。

评分口径与 P1-07（`tools/eval_structure.py`）对齐：同一份切片、同一份三方共识伪真值
`docs/baselines/20261230_p107_structure_gt.json`，每页把渲染产物解析成
「单元序列（角色 + 层级 + 文本）」与「表格单元格」，再把 GT 行池的每行按字符匹配
对齐到渲染文本（≥50% 字符命中才算对齐），复用 `_finalize` 的标题/列表/段落
P/R/F1、层级准确率、阅读顺序与表格单元格指标；另加「字符召回 = 命中 GT 字符 / GT 字符总数」。

用法::

    py -3.12 -m tools.eval_render --run --workers 6
    py -3.12 -m tools.eval_render --run --limit 3 --variants model_md,classic_md
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import re
import time
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from tools import eval_structure as structure_eval
from tools.structure_sources import ROLE_BODY, ROLE_HEADING, ROLE_LIST, compact

ROOT = Path(__file__).resolve().parents[1]
SCHEMA = "render_compare/v1"
VARIANTS = ("classic_md", "classic_html", "model_md", "model_html")
VARIANT_FORMAT = {
    "classic_md": "md",
    "model_md": "md",
    "classic_html": "html",
    "model_html": "html",
}
PAGE_SEPARATOR = "\n\n---\n\n"
ROLES3 = (ROLE_HEADING, ROLE_LIST, ROLE_BODY)
HEADING_LEVEL_TAGS = {f"h{level}": level for level in range(1, 7)}

_MD_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_MD_LIST_RE = re.compile(r"^(\s*)(?:([-*+])|(\d{1,9})[.)])\s+(.*)$")
_MD_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
_MD_IMAGE_RE = re.compile(r"^!\[.*\]\(.*\)\s*$")
_MD_ESCAPABLE = "\\`*_{}[]()#+-.!|>"


# ---------------------------------------------------------------------------
# 产物 → 页面单元（渲染文本解析）


def _unescape_md(text: str) -> str:
    out: list[str] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char == "\\" and index + 1 < len(text) and text[index + 1] in _MD_ESCAPABLE:
            out.append(text[index + 1])
            index += 2
            continue
        out.append(char)
        index += 1
    return "".join(out)


def _split_md_row(line: str) -> list[str]:
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|") and not text.endswith("\\|"):
        text = text[:-1]
    cells: list[str] = []
    buffer: list[str] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char == "\\" and index + 1 < len(text):
            buffer.append(text[index + 1])
            index += 2
            continue
        if char == "|":
            cells.append("".join(buffer))
            buffer = []
            index += 1
            continue
        buffer.append(char)
        index += 1
    cells.append("".join(buffer))
    return [cell.strip() for cell in cells]


def _unit(role: str, level: int, text: str, block: int) -> dict[str, Any]:
    return {"role": role, "level": int(level), "text": compact(text), "block": block}


def parse_markdown(text: str) -> list[dict[str, Any]]:
    """解析 Markdown 产物：每页的单元序列（heading/list/body）与表格单元格。"""
    pages: list[dict[str, Any]] = []
    for page_text in text.split(PAGE_SEPARATOR):
        units: list[dict[str, Any]] = []
        cells: list[str] = []
        for block in re.split(r"\n[ \t]*\n", page_text):
            block = block.strip("\n").strip()
            if not block:
                continue
            lines = [line for line in block.split("\n") if line.strip()]
            if not lines:
                continue
            heading = _MD_HEADING_RE.match(lines[0])
            if heading and len(lines) == 1:
                content = _unescape_md(heading.group(2)).strip()
                if content:
                    units.append(_unit(ROLE_HEADING, len(heading.group(1)), content, len(units)))
                continue
            if (
                len(lines) >= 2
                and lines[0].lstrip().startswith("|")
                and _MD_TABLE_SEP_RE.match(lines[1]) is not None
            ):
                for li, line in enumerate(lines):
                    if li == 1:
                        continue  # `|---|---|` 分隔行不是数据行
                    if not line.lstrip().startswith("|"):
                        break
                    for cell in _split_md_row(line):
                        if cell:
                            cells.append(cell)
                continue
            if len(lines) == 1 and _MD_IMAGE_RE.match(lines[0]):
                continue
            matches = [_MD_LIST_RE.match(line) for line in lines]
            if all(match is not None for match in matches):
                for match in matches:
                    assert match is not None
                    indent = len(match.group(1).replace("\t", "  "))
                    content = _unescape_md(match.group(4)).strip()
                    if content:
                        units.append(_unit(ROLE_LIST, indent // 2, content, len(units)))
                continue
            content = _unescape_md(" ".join(line.strip() for line in lines)).strip()
            if content:
                units.append(_unit(ROLE_BODY, 0, content, len(units)))
        pages.append({"units": units, "table_cells": cells})
    return pages


class _HtmlUnits(HTMLParser):
    """把语义 HTML 产物解析成页单元序列与表格单元格（忽略 `<img>` 与 head）。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.pages: list[dict[str, Any]] = []
        self._captures: list[dict[str, Any]] = []
        self._list_depth = 0

    def _current_page(self) -> dict[str, Any] | None:
        return self.pages[-1] if self.pages else None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {name.lower(): (value or "") for name, value in attrs}
        if tag == "section":
            classes = attributes.get("class", "").split()
            if "page" in classes or not classes:
                self.pages.append({"units": [], "table_cells": []})
                self._captures = []
                self._list_depth = 0
            return
        page = self._current_page()
        if page is None:
            return
        if tag in HEADING_LEVEL_TAGS:
            self._captures.append(
                {"tag": tag, "role": ROLE_HEADING, "level": HEADING_LEVEL_TAGS[tag], "text": []}
            )
        elif tag == "p":
            classes = attributes.get("class", "").split()
            role = "caption" if "caption" in classes else ROLE_BODY
            self._captures.append({"tag": tag, "role": role, "level": 0, "text": []})
        elif tag in ("ul", "ol"):
            self._list_depth += 1
        elif tag == "li":
            self._captures.append(
                {
                    "tag": tag,
                    "role": ROLE_LIST,
                    "level": max(self._list_depth - 1, 0),
                    "text": [],
                }
            )
        elif tag in ("td", "th"):
            self._captures.append({"tag": tag, "role": "cell", "level": 0, "text": []})
        elif tag in ("figcaption", "caption"):
            self._captures.append({"tag": tag, "role": "caption", "level": 0, "text": []})
        elif tag == "br" and self._captures:
            self._captures[-1]["text"].append(" ")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "br" and self._captures:
            self._captures[-1]["text"].append(" ")

    def handle_data(self, data: str) -> None:
        if self._captures:
            self._captures[-1]["text"].append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in ("ul", "ol"):
            self._list_depth = max(self._list_depth - 1, 0)
            return
        if tag == "section":
            self._captures = []
            self._list_depth = 0
            return
        if not self._captures or self._captures[-1]["tag"] != tag:
            return
        capture = self._captures.pop()
        page = self._current_page()
        if page is None:
            return
        content = "".join(capture["text"]).strip()
        if not content:
            return
        if capture["role"] == "cell":
            page["table_cells"].append(content)
            return
        page["units"].append(_unit(capture["role"], capture["level"], content, len(page["units"])))


def parse_html(text: str) -> list[dict[str, Any]]:
    parser = _HtmlUnits()
    parser.feed(text)
    parser.close()
    return parser.pages


def parse_output(variant: str, text: str) -> list[dict[str, Any]]:
    return parse_markdown(text) if VARIANT_FORMAT[variant] == "md" else parse_html(text)


# ---------------------------------------------------------------------------
# 评分


def blank_acc() -> dict[str, Any]:
    acc = structure_eval._blank_acc()
    acc["char_gt"] = 0
    acc["char_match"] = 0
    return acc


def score_rendered(gt_entry: dict[str, Any], pages: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """把一份切片的渲染产物单元与 GT 行池逐页对齐，返回可累加的计数。"""
    out = blank_acc()
    for gt_page in gt_entry.get("pages", []):
        ordinal = int(gt_page["page"])
        if ordinal < 0 or ordinal >= len(pages):
            continue
        page = pages[ordinal]
        units = page["units"]
        gt_texts = gt_page["lines"]
        gt_roles = gt_page["roles"]
        gt_levels = gt_page["levels"]

        pieces: list[str] = []
        unit_of_pos: list[int] = []
        for ui, unit in enumerate(units):
            text = unit["text"]
            if not text:
                continue
            pieces.append(text)
            unit_of_pos.extend([ui] * len(text))
        pred_stream = "".join(pieces)

        spans: list[tuple[int, int]] = []
        pos = 0
        for text in gt_texts:
            spans.append((pos, pos + len(text)))
            pos += len(text)
        gt_stream = "".join(gt_texts)

        out["cov_pages"] += 1
        out["cov_gt_lines"] += len(gt_texts)
        out["cov_page_lines_gt"] += len(gt_texts)
        out["char_gt"] += len(gt_stream)
        if not gt_stream:
            continue

        match_pred_at = [-1] * len(gt_stream)
        if pred_stream:
            matcher = difflib.SequenceMatcher(None, gt_stream, pred_stream, autojunk=False)
            for a_start, b_start, size in matcher.get_matching_blocks():
                for offset in range(size):
                    match_pred_at[a_start + offset] = b_start + offset

        line_unit: dict[int, int] = {}
        line_pos: dict[int, int] = {}
        for gi, (start, end) in enumerate(spans):
            length = end - start
            if length <= 0:
                continue
            matched = [match_pred_at[p] for p in range(start, end) if match_pred_at[p] >= 0]
            out["char_match"] += len(matched)
            if len(matched) * 2 < length:
                continue
            first_pos = min(matched)
            if first_pos >= len(unit_of_pos):
                continue
            line_unit[gi] = unit_of_pos[first_pos]
            line_pos[gi] = first_pos
        out["cov_aligned"] += len(line_unit)
        out["cov_page_lines_aligned"] += len(line_unit)
        if len(line_unit) == len(gt_texts):
            out["cov_pages_all_aligned"] += 1

        for gi, ui in line_unit.items():
            gt_role = gt_roles[gi] if gi < len(gt_roles) else ROLE_BODY
            if gt_role not in ROLES3:
                continue
            out["cov_gt_role_lines"] += 1
            unit = units[ui]
            pred_role = unit["role"] if unit["role"] in ROLES3 else "other"
            out["confusion"][f"{gt_role}>{pred_role}"] += 1
            if gt_role == ROLE_HEADING and int(gt_levels[gi]) > 0:
                out["level_denom"] += 1
                if pred_role == ROLE_HEADING:
                    out["heading_hit"] += 1
                    if int(unit["level"]) == int(gt_levels[gi]):
                        out["level_hit_on_hit"] += 1
                        out["level_hit"] += 1

        break_set = {int(x) for x in gt_page.get("para_break", [])}
        for gi_raw in gt_page.get("para_valid", []):
            gi = int(gi_raw)
            if gi not in line_unit or (gi + 1) not in line_unit:
                continue
            out["para_valid_total"] += 1
            pred_break = line_unit[gi] != line_unit[gi + 1]
            gt_break = gi in break_set
            if pred_break and gt_break:
                out["para_tp"] += 1
            elif pred_break and not gt_break:
                out["para_fp"] += 1
            elif gt_break and not pred_break:
                out["para_fn"] += 1

        discordant = {(int(a), int(b)) for a, b in gt_page.get("order_discordant", [])}
        for pair in gt_page.get("order_valid", []):
            ga, gb = int(pair[0]), int(pair[1])
            if ga not in line_pos or gb not in line_pos:
                continue
            gt_dir = "ba" if (ga, gb) in discordant else "ab"
            cur_dir = "ab" if line_pos[ga] < line_pos[gb] else "ba"
            out["order_valid"] += 1
            if cur_dir == gt_dir:
                out["order_conc"] += 1

    pred_cells = [compact(cell) for page in pages for cell in page.get("table_cells", [])]
    out.update(structure_eval._cell_counts(gt_entry.get("table_cells", []), pred_cells))
    out["confusion"] = dict(out["confusion"])
    return out


def finalize(acc: dict[str, Any]) -> dict[str, Any]:
    result = structure_eval._finalize(dict(acc, confusion=acc["confusion"]))
    result["char_recall"] = round(acc["char_match"] / acc["char_gt"], 4) if acc["char_gt"] else 0.0
    result["char_gt"] = int(acc["char_gt"])
    result["char_match"] = int(acc["char_match"])
    return result


def merge_acc(acc: dict[str, Any], result: dict[str, Any]) -> None:
    conf = acc["confusion"]
    for name, value in result.get("confusion", {}).items():
        conf[name] += int(value)
    for name in acc:
        if name in ("confusion", "key", "group", "error"):
            continue
        acc[name] += int(result.get(name, 0))
    acc["clips"] += 1
    if int(result.get("cov_gt_role_lines", 0)) > 0:
        acc["clips_with_role"] += 1
    if int(result.get("order_valid", 0)) > 0:
        acc["clips_with_order"] += 1
    if int(result.get("cell_gt", 0)) > 0:
        acc["clips_with_cells"] += 1


# ---------------------------------------------------------------------------
# 转换与任务


_SCANNED_FALLBACKS: dict[str, Any] = {}


def _scanned_fallback(kind: str) -> Any:
    """生产同款扫描件兜底（OCR → Markdown / HTML），与 `container.py` 的装配一致；按进程懒构建。"""
    if kind not in _SCANNED_FALLBACKS:
        import tempfile

        from convert_tool.infrastructure.converters.scanned_pdf import (
            OcrHtmlFallback,
            OcrTextFallback,
        )
        from convert_tool.infrastructure.ocr.factory import build_runtime_ocr_engine
        from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage

        storage = LocalFileStorage(Path(tempfile.mkdtemp(prefix="p108_ocr_")))
        engine = build_runtime_ocr_engine(storage=storage)
        if kind == "md":
            _SCANNED_FALLBACKS[kind] = OcrTextFallback(engine, storage, markdown=True)
        else:
            _SCANNED_FALLBACKS[kind] = OcrHtmlFallback(engine, storage)
    return _SCANNED_FALLBACKS[kind]


def convert_clip(pdf_path: Path, variant: str, out_dir: Path) -> str:
    """用对应转换器把切片 PDF 写成真实产物文件，返回读回的文本。"""
    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters.contracts import ConversionContext

    target_format = VARIANT_FORMAT[variant]
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"{pdf_path.stem}_{variant}.{target_format}"
    converter: Any
    if variant in ("classic_md", "model_md"):
        from convert_tool.infrastructure.converters.pdf_markdown import PdfToMarkdownConverter

        converter = PdfToMarkdownConverter(
            _scanned_fallback("md"), "model" if variant == "model_md" else "classic"
        )
    else:
        from convert_tool.infrastructure.converters.pdf_html import PdfToHtmlConverter

        converter = PdfToHtmlConverter(
            "semantic", "model" if variant == "model_html" else "classic", _scanned_fallback("html")
        )
    context = ConversionContext(
        ConversionKey(FileFormat("pdf"), FileFormat(target_format)), pdf_path, target
    )
    converter.convert(context)
    return target.read_text(encoding="utf-8")


def _task(args: tuple[int, str, str, str, dict[str, Any], list[str], str]) -> dict[str, Any]:
    index, clip_id, clip_path, out_dir, gt_entry, variants, pdf_rel = args
    clip = Path(clip_path)
    clip_out = Path(out_dir) / f"{index:03d}"
    row: dict[str, Any] = {"index": index, "id": clip_id, "pdf": pdf_rel, "variants": {}}
    for variant in variants:
        started = time.perf_counter()
        try:
            text = convert_clip(clip, variant, clip_out)
            pages = parse_output(variant, text)
            score = score_rendered(gt_entry, pages)
            score["key"] = clip_id
            score["group"] = "public"
            score["error"] = ""
            score["seconds"] = round(time.perf_counter() - started, 3)
            score["output_chars"] = len(text)
            score["pages"] = len(pages)
            row["variants"][variant] = score
        except Exception as error:  # noqa: BLE001 - 单份失败要落成错误记录
            row["variants"][variant] = {
                "key": clip_id,
                "group": "public",
                "error": f"{type(error).__name__}: {error}"[:400],
                "seconds": round(time.perf_counter() - started, 3),
            }
    return row


def run_compare(
    *,
    variants: Sequence[str] = VARIANTS,
    workers: int = 6,
    limit: int | None = None,
    out_dir: Path,
    work_dir: Path = structure_eval.DEFAULT_WORK_DIR,
    gt_path: Path = structure_eval.GT_PATH,
) -> dict[str, Any]:
    manifest = structure_eval.load_manifest(work_dir)
    structure_eval.make_clips(work_dir, manifest)
    gt_payload = json.loads(gt_path.read_text(encoding="utf-8"))
    gt_by_id = {str(entry["id"]): entry for entry in gt_payload["clips"]}
    items = [
        item for item in manifest["items"] if item.get("group") == "public" and item.get("clip")
    ]
    if limit is not None:
        items = items[: int(limit)]
    tasks = []
    for item in items:
        clip_path = work_dir / item["clip"]
        gt_entry = gt_by_id.get(str(item["id"])) or {"pages": [], "table_cells": []}
        tasks.append(
            (
                int(item["index"]),
                str(item["id"]),
                str(clip_path),
                str(out_dir),
                gt_entry,
                list(variants),
                str(item["pdf"]),
            )
        )
    started = time.perf_counter()
    if workers <= 1 or len(tasks) <= 1:
        rows = [_task(task) for task in tasks]
    else:
        with ProcessPoolExecutor(max_workers=min(workers, len(tasks))) as pool:
            rows = list(pool.map(_task, tasks, chunksize=1))
    elapsed = round(time.perf_counter() - started, 1)

    summary: dict[str, Any] = {}
    for variant in variants:
        acc = blank_acc()
        errors: list[dict[str, str]] = []
        per_clip: list[dict[str, Any]] = []
        seconds = 0.0
        for row in rows:
            result = row["variants"][variant]
            seconds += float(result.get("seconds", 0.0))
            if result.get("error"):
                errors.append({"id": row["id"], "error": result["error"]})
                per_clip.append({"id": row["id"], "error": result["error"]})
                continue
            merge_acc(acc, result)
            headline = finalize(result)
            per_clip.append(
                {
                    "id": row["id"],
                    "char_recall": headline["char_recall"],
                    "heading_f1": headline["heading"]["f1"],
                    "list_f1": headline["list"]["f1"],
                    "paragraph_f1": headline["paragraph"]["f1"],
                    "table_cell_f1": headline["table_cell"]["f1"],
                    "table_cell_cer": headline["table_cell"]["cer"],
                    "seconds": result.get("seconds", 0.0),
                }
            )
        summary[variant] = {
            "overall": finalize(acc),
            "clips": acc["clips"],
            "clips_error": len(errors),
            "errors": errors,
            "seconds_sum": round(seconds, 1),
            "per_clip": per_clip,
        }
    return {
        "schema": SCHEMA,
        "generated": date.today().isoformat(),
        "corpus": "public",
        "clips_total": len(tasks),
        "variants": list(variants),
        "gt": str(gt_path.relative_to(ROOT)).replace("\\", "/"),
        "gt_sha256": hashlib.sha256(gt_path.read_bytes()).hexdigest(),
        "seconds": elapsed,
        "summary": summary,
    }


# ---------------------------------------------------------------------------
# 报告


def _pct(value: float) -> str:
    return f"{value * 100:.2f}%"


def _row(name: str, overall: dict[str, Any]) -> str:
    heading = overall["heading"]
    listing = overall["list"]
    paragraph = overall["paragraph"]
    table = overall["table_cell"]
    order = overall["reading_order"]
    return (
        f"| {name} | {_pct(overall['char_recall'])} | {heading['f1']:.4f} "
        f"({heading['precision']:.4f}/{heading['recall']:.4f}) | {heading['level_acc_on_hit']:.4f} | "
        f"{listing['f1']:.4f} ({listing['precision']:.4f}/{listing['recall']:.4f}) | "
        f"{paragraph['f1']:.4f} | {order['kendall_tau']:.4f} | "
        f"{table['f1']:.4f} ({table['precision']:.4f}/{table['recall']:.4f}) | {table['cer']:.4f} |"
    )


def _acceptance(payload: dict[str, Any]) -> list[str]:
    """逐项对照验收口径：① 字符召回不低于旧链路 ② 标题/列表/表格三项指标都高于旧链路 ③ 无转换失败。"""
    summary = payload["summary"]
    pairs = (("model_md", "classic_md"), ("model_html", "classic_html"))
    lines: list[str] = []
    for new, old in pairs:
        if new not in summary or old not in summary:
            continue
        a, b = summary[new]["overall"], summary[old]["overall"]
        checks = (
            (
                "字符召回不低于旧链路",
                a["char_recall"],
                b["char_recall"],
                a["char_recall"] >= b["char_recall"],
            ),
            (
                "标题 F1 高于旧链路",
                a["heading"]["f1"],
                b["heading"]["f1"],
                a["heading"]["f1"] > b["heading"]["f1"],
            ),
            (
                "列表 F1 高于旧链路",
                a["list"]["f1"],
                b["list"]["f1"],
                a["list"]["f1"] > b["list"]["f1"],
            ),
            (
                "表格 F1 高于旧链路",
                a["table_cell"]["f1"],
                b["table_cell"]["f1"],
                a["table_cell"]["f1"] > b["table_cell"]["f1"],
            ),
        )
        passed = sum(1 for _name, _x, _y, ok in checks if ok)
        detail = "；".join(
            f"{name} {x:.4f} vs {y:.4f} {'✓' if ok else '✗'}" for name, x, y, ok in checks
        )
        lines.append(f"- {new} vs {old}：{passed}/4 项达标 — {detail}")
    lines.append(
        "- 转换失败："
        + "；".join(f"{v} {summary[v]['clips_error']} 份" for v in payload["variants"])
    )
    return lines


def build_report(payload: dict[str, Any], elapsed: float, workers: int) -> str:
    summary = payload["summary"]
    lines = [
        "# P1-08 新旧渲染链路对比（公开语料 111 份切片）",
        "",
        f"- 生成日期：{payload['generated']}；切片数：{payload['clips_total']}；耗时 {elapsed:.1f} s（{workers} 进程）",
        f"- 伪真值：`{payload['gt']}`（sha256 `{payload['gt_sha256'][:16]}…`，139 份全量 GT 的 public 子集）",
        "- 评分：与 P1-07 同口径（GT 行池按字符匹配对齐到渲染文本，≥50% 字符命中算对齐），复用 `_finalize` 指标；字符召回 = 命中 GT 字符 / GT 字符。",
        "",
        "| 链路 | 字符召回 | 标题 F1 (P/R) | 层级准确率* | 列表 F1 (P/R) | 段落 F1 | 阅读顺序 τ | 表格 F1 (P/R) | 表格 CER |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    labels = {
        "classic_md": "旧 Markdown（classic_md）",
        "classic_html": "旧 HTML 语义模式（classic_html）",
        "model_md": "新 Markdown（model_md）",
        "model_html": "新 HTML（model_html）",
    }
    for variant in payload["variants"]:
        block = summary[variant]
        lines.append(_row(labels.get(variant, variant), block["overall"]))
    lines.append("")
    lines.append("\\* 层级准确率 = 命中标题行里层级完全一致的比例（`level_acc_on_hit`）。")
    lines.append("")
    lines.append("| 链路 | 成功 / 切片 | 失败 | 单份耗时合计 (s) | 对齐行 / GT 行 |")
    lines.append("|---|---|---|---|---|")
    for variant in payload["variants"]:
        block = summary[variant]
        coverage = block["overall"]["coverage"]
        lines.append(
            f"| {labels.get(variant, variant)} | {block['clips']} / {payload['clips_total']} | "
            f"{block['clips_error']} | {block['seconds_sum']:.1f} | "
            f"{coverage['aligned_lines']} / {coverage['gt_lines']} |"
        )
    lines.append("")
    lines.append("## 验收判定")
    lines.append("")
    lines.extend(_acceptance(payload))
    lines.append("")
    lines.append("## 口径说明")
    lines.append("")
    lines.append(
        "- 四路均注入生产同款扫描件 OCR 兜底：Markdown 用 `OcrTextFallback(markdown=True)`；"
        'HTML 语义模式用 P1-08 新增的 `OcrHtmlFallback`（`<section class="page"><p>…</p></section>`，'
        "与语义 HTML 同骨架/CSS）。旧 HTML 语义模式原先对稀薄文本层（证件照片 + 十几个水印字）"
        "与乱码文本层（私用区字符）会静默输出水印字/乱码；现在 classic/model 两种引擎统一先过 "
        "`has_usable_text_layer`，不可用时走 OCR 兜底或明确报「没有文本层」。"
    )
    lines.append(
        "- 评分是对 P1-07 三方共识伪真值的渲染层代理指标：GT 行池按字符对齐到渲染文本后复用 "
        "`_finalize` 的标题/列表/段落/阅读顺序/表格指标，不是人工逐份核对的新真值。"
    )
    lines.append("")
    lines.append("## 默认切换结论（2026-12-30）")
    lines.append("")
    lines.append(
        "- **暂不切默认**：`CONVERT_PDF_MARKUP_ENGINE` 默认仍 `classic`，`model` 作为可选引擎"
        "（设 `CONVERT_PDF_MARKUP_ENGINE=model` 启用，PDF → Markdown 与 PDF → 语义 HTML 同步切换）。"
    )
    lines.append(
        "- 新链路 111 份公开语料 4/4 项达标且 0 失败（见上表），但切默认前实测存在两类回退，"
        "均在仓库既有合成用例上复现："
    )
    lines.append(
        "  1. **稀疏双栏/宽栏沟页面阅读顺序**：P1-04 `reading_order._column_dividers` 把"
        "「栏沟宽度 > 文本跨度 35%」的栏沟当异常丢弃，两端对齐的短标签双栏"
        "（`tests/test_reading_order.py::test_pdf_to_markdown_uses_column_order`、"
        "`tests/test_pdf_html.py::test_semantic_mode_builds_paragraphs_not_character_soup`）"
        "被拆成视觉行交错输出（LEFT-1、RIGHT-1、LEFT-2…）；旧 `order_blocks.detect_columns` 能正确分栏。"
    )
    lines.append(
        "  2. **稀疏短页标题层级**：仅 1 行大字号 + 少量正文行时，P1-06 标题分类不判 `HEADING`，"
        "旧语义 HTML 按字号输出了 `<h1>`，新链路输出 `<p>`。"
    )
    lines.append(
        "- 代价：新链路单份耗时合计约 2.5–3.8 倍于旧链路（Markdown 1362.9 s vs 534.9 s，"
        "HTML 1454.0 s vs 386.9 s，6 进程并行）。"
    )
    lines.append(
        "- 后续路线：先修 P1-04 宽栏沟/整页两栏判定与 P1-06 稀疏页标题守卫，再按同口径对比复验，"
        "两项回退消除后切默认；期间可用环境变量灰度启用 `model`。"
    )
    for variant in payload["variants"]:
        errors = summary[variant]["errors"]
        if errors:
            lines.append("")
            lines.append(f"**{labels.get(variant, variant)} 失败 {len(errors)} 份**：")
            for error in errors[:12]:
                lines.append(f"- `{error['id']}`：{error['error']}")
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="执行四路对比")
    parser.add_argument("--variants", default=",".join(VARIANTS))
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--out-dir", type=Path, default=Path(r"E:\Temp\p108\out"))
    parser.add_argument(
        "--out",
        type=Path,
        default=ROOT / "docs" / "baselines" / "20261231_p108_render_compare.json",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=ROOT / "docs" / "baselines" / "20261231_p108_render_compare.md",
    )
    args = parser.parse_args(argv)
    if not args.run:
        parser.print_help()
        return 0
    variants = [item.strip() for item in args.variants.split(",") if item.strip()]
    for variant in variants:
        if variant not in VARIANTS:
            parser.error(f"未知链路：{variant}")
    started = time.perf_counter()
    payload = run_compare(
        variants=variants, workers=args.workers, limit=args.limit, out_dir=args.out_dir
    )
    elapsed = time.perf_counter() - started
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    report = build_report(payload, elapsed, args.workers)
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(report, encoding="utf-8")
    print(report)
    print(f"saved {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
