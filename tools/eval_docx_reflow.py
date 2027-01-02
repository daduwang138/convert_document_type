"""P2-01 可重排 Word（docx_reflow）结构评测：真实写出 .docx 再解析，与 P1-07 伪真值同口径比较。

流程与 P1-07 结构门禁对齐（同一份 168 份有 GT 页的切片、同一份 GT、同一套 ``_finalize`` 指标）：
1. ``assemble_document_model(clip)`` → ``docx_reflow.write_docx`` 写出真实 ``.docx``；
2. 用 python-docx 解析产物 XML：内置 ``Heading N`` 样式 → 标题层级；``w:numPr`` → 列表层级；
   ``Caption`` 样式 → 题注（非三项评分角色）；普通段落 → 正文；表格 ``w:tc`` 文本 → 表格单元格；
3. 可重排 Word 是连续流，没有页边界，因此把 GT 全部页的行按顺序拼成全局行流，与 docx 单元流
   按字符对齐（≥50% 字符命中算对齐），再按页内 ``para_valid``/``order_valid`` 计算段落边界与阅读顺序；
4. 对照 ``docs/baselines/structure_baseline.json`` 的 P1-07 基线逐项判定（标题 P/R/F1+层级、列表、
   段落、阅读顺序、表格单元格 F1/CER；可编辑块占比按 docx 是否含文本框/固定定位对象统计）。

用法::

    py -3.12 -m tools.eval_docx_reflow --run --workers 6
    py -3.12 -m tools.eval_docx_reflow --run --limit 5
"""

from __future__ import annotations

import argparse
import difflib
import json
import time
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from pathlib import Path
from typing import Any

from tools import eval_render, eval_structure
from tools.structure_sources import ROLE_BODY, ROLE_HEADING, ROLE_LIST, compact, normalize_cell

ROOT = Path(__file__).resolve().parents[1]
BASELINE_PATH = ROOT / "docs" / "baselines" / "structure_baseline.json"
DEFAULT_OUT = ROOT / "docs" / "baselines" / "20261231_p201_reflow_eval.json"
DEFAULT_REPORT = ROOT / "docs" / "baselines" / "20261231_p201_reflow_eval.md"
ROLES3 = {ROLE_BODY, ROLE_HEADING, ROLE_LIST}


def parse_docx(path: Path) -> tuple[list[dict[str, Any]], list[str], dict[str, Any]]:
    """把真实 .docx 解析成「单元流 + 表格单元格 + 可编辑统计」。"""
    from docx import Document
    from docx.oxml.ns import qn

    document = Document(str(path))
    para_map = {paragraph._p: paragraph for paragraph in document.paragraphs}
    body = document.element.body
    units: list[dict[str, Any]] = []
    cells: list[str] = []
    editable = 0
    fixed = 0
    table_count = 0
    for child in body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            if child.find(".//" + qn("w:txbxContent")) is not None:
                fixed += 1
                continue
            paragraph = para_map.get(child)
            if paragraph is None:
                continue
            text = compact(paragraph.text)
            if not text:
                continue
            editable += 1
            style_name = paragraph.style.name if paragraph.style is not None else ""
            level = 0
            if style_name.startswith("Heading "):
                try:
                    level = int(style_name.split()[-1])
                except ValueError:
                    level = 1
                role = ROLE_HEADING
            elif style_name == "Caption":
                role = "caption"
            else:
                role = ROLE_BODY
            p_pr = child.find(qn("w:pPr"))
            num_pr = p_pr.find(qn("w:numPr")) if p_pr is not None else None
            if num_pr is not None and role == ROLE_BODY:
                role = ROLE_LIST
                ilvl = num_pr.find(qn("w:ilvl"))
                level = int(ilvl.get(qn("w:val"))) if ilvl is not None else 0
            units.append({"role": role, "level": level, "text": text})
        elif tag == "tbl":
            table_count += 1
            if child.find(".//" + qn("w:txbxContent")) is not None:
                fixed += 1
            else:
                editable += 1
            for tc in child.iter(qn("w:tc")):
                text = normalize_cell("".join(node.text or "" for node in tc.iter(qn("w:t"))))
                if text:
                    cells.append(text)
    stats = {
        "units": len(units),
        "editable_blocks": editable,
        "fixed_blocks": fixed,
        "editable_ratio": editable / (editable + fixed) if editable + fixed else 0.0,
        "all_editable": fixed == 0 and editable > 0,
        "tables": table_count,
    }
    return units, cells, stats


def score_docx_stream(
    gt_entry: dict[str, Any], units: Sequence[dict[str, Any]], pred_cells: Sequence[str]
) -> dict[str, Any]:
    """连续流版 ``eval_render.score_rendered``：GT 多页行拼接成全局行流对齐。"""
    out = eval_render.blank_acc()
    gt_texts: list[str] = []
    gt_roles: list[str] = []
    gt_levels: list[int] = []
    page_offsets: list[int] = []
    page_para: list[tuple[int, list[int], set[int]]] = []
    page_order: list[tuple[int, list[list[int]], set[tuple[int, int]]]] = []
    for gt_page in sorted(gt_entry.get("pages", []), key=lambda page: int(page["page"])):
        offset = len(gt_texts)
        page_offsets.append(offset)
        lines = gt_page.get("lines", [])
        roles = gt_page.get("roles", [])
        levels = gt_page.get("levels", [])
        gt_texts.extend(lines)
        gt_roles.extend(roles[i] if i < len(roles) else ROLE_BODY for i in range(len(lines)))
        gt_levels.extend(int(levels[i]) if i < len(levels) else 0 for i in range(len(lines)))
        page_para.append(
            (
                offset,
                [int(x) for x in gt_page.get("para_valid", [])],
                {int(x) for x in gt_page.get("para_break", [])},
            )
        )
        page_order.append(
            (
                offset,
                [[int(a), int(b)] for a, b in gt_page.get("order_valid", [])],
                {(int(a), int(b)) for a, b in gt_page.get("order_discordant", [])},
            )
        )

    pieces: list[str] = []
    unit_of_pos: list[int] = []
    for ui, unit in enumerate(units):
        text = unit["text"]
        if not text:
            continue
        pieces.append(text)
        unit_of_pos.extend([ui] * len(text))
        pieces.append("\n")
        unit_of_pos.append(-1)
    pred_stream = "".join(pieces)
    spans: list[tuple[int, int]] = []
    # GT 行之间加换行分隔，避免行尾与下一行行首跨行伪匹配。
    gt_stream = "\n".join(gt_texts)
    pos = 0
    for text in gt_texts:
        spans.append((pos, pos + len(text)))
        pos += len(text) + 1

    out["cov_pages"] = len(gt_entry.get("pages", []))
    out["cov_gt_lines"] = len(gt_texts)
    out["cov_page_lines_gt"] = len(gt_texts)
    out["char_gt"] = len(gt_stream)
    match_pred_at = [-1] * len(gt_stream)
    if pred_stream and gt_stream:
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
    out["cov_aligned"] = len(line_unit)
    out["cov_page_lines_aligned"] = len(line_unit)
    aligned_all_pages = 0
    bounds = [*page_offsets, len(gt_texts)]
    for index in range(len(page_offsets)):
        start, end = bounds[index], bounds[index + 1]
        if end > start and all(gi in line_unit for gi in range(start, end)):
            aligned_all_pages += 1
    out["cov_pages_all_aligned"] = aligned_all_pages

    for gi in range(len(gt_texts)):
        gt_role = gt_roles[gi]
        if gt_role not in ROLES3 or gi not in line_unit:
            continue
        out["cov_gt_role_lines"] += 1
        unit = units[line_unit[gi]]
        pred_role = unit["role"] if unit["role"] in ROLES3 else "other"
        out["confusion"][f"{gt_role}>{pred_role}"] += 1
        if gt_role == ROLE_HEADING and gt_levels[gi] > 0:
            out["level_denom"] += 1
            if pred_role == ROLE_HEADING:
                out["heading_hit"] += 1
                if int(unit["level"]) == gt_levels[gi]:
                    out["level_hit_on_hit"] += 1
                    out["level_hit"] += 1

    for offset, valid, break_set in page_para:
        for local in valid:
            gi = offset + local
            gnext = gi + 1
            if gi not in line_unit or gnext not in line_unit:
                continue
            out["para_valid_total"] += 1
            pred_break = line_unit[gi] != line_unit[gnext]
            gt_break = local in break_set
            if pred_break and gt_break:
                out["para_tp"] += 1
            elif pred_break and not gt_break:
                out["para_fp"] += 1
            elif gt_break and not pred_break:
                out["para_fn"] += 1

    for offset, valid_pairs, discordant in page_order:
        for ga_local, gb_local in valid_pairs:
            ga, gb = offset + ga_local, offset + gb_local
            if ga not in line_pos or gb not in line_pos:
                continue
            gt_dir = "ba" if (ga_local, gb_local) in discordant else "ab"
            cur_dir = "ab" if line_pos[ga] < line_pos[gb] else "ba"
            out["order_valid"] += 1
            if cur_dir == gt_dir:
                out["order_conc"] += 1

    pred_compact = [normalize_cell(cell) for cell in pred_cells]
    out.update(eval_structure._cell_counts(gt_entry.get("table_cells", []), pred_compact))
    return out


def _task(args: tuple[int, str, str, str, str, str, dict[str, Any]]) -> dict[str, Any]:
    index, clip_id, group, clip_path, out_dir, pdf_rel, gt_entry = args
    clip = Path(clip_path)
    target = Path(out_dir) / f"{index:03d}" / f"{clip.stem}.docx"
    started = time.perf_counter()
    try:
        from convert_tool.infrastructure.document_ir.assemble import assemble_document_model
        from convert_tool.infrastructure.document_ir.render.docx_reflow import write_docx

        model = assemble_document_model(clip)
        write_docx(model, target)
        units, cells, stats = parse_docx(target)
        acc = score_docx_stream(gt_entry, units, cells)
        acc["key"] = clip_id
        acc["group"] = group
        acc["error"] = ""
        acc["seconds"] = round(time.perf_counter() - started, 3)
        acc.update({f"docx_{key}": value for key, value in stats.items()})
        return acc
    except Exception as error:  # noqa: BLE001
        return {
            "key": clip_id,
            "group": group,
            "error": f"{type(error).__name__}: {error}"[:400],
            "seconds": round(time.perf_counter() - started, 3),
        }


def run(
    *,
    workers: int = 6,
    limit: int | None = None,
    out_dir: Path,
    work_dir: Path = eval_structure.DEFAULT_WORK_DIR,
    gt_path: Path = eval_structure.GT_PATH,
    out_path: Path = DEFAULT_OUT,
) -> dict[str, Any]:
    manifest = eval_structure.load_manifest(work_dir)
    eval_structure.make_clips(work_dir, manifest)
    gt_payload = json.loads(gt_path.read_text(encoding="utf-8"))
    gt_by_id = {str(entry["id"]): entry for entry in gt_payload["clips"]}
    items: list[dict[str, Any]] = []
    for item in manifest["items"]:
        entry = gt_by_id.get(str(item["id"]))
        if item.get("clip") and entry and entry.get("pages"):
            items.append(item)
    if limit is not None:
        items = items[: int(limit)]
    tasks = [
        (
            int(item["index"]),
            str(item["id"]),
            str(item.get("group", "")),
            str(work_dir / item["clip"]),
            str(out_dir),
            str(item["pdf"]),
            gt_by_id[str(item["id"])],
        )
        for item in items
    ]
    started = time.perf_counter()
    if workers <= 1 or len(tasks) <= 1:
        rows = [_task(task) for task in tasks]
    else:
        with ProcessPoolExecutor(max_workers=min(workers, len(tasks))) as pool:
            rows = list(pool.map(_task, tasks, chunksize=1))
    elapsed = round(time.perf_counter() - started, 1)

    acc = eval_render.blank_acc()
    errors: list[dict[str, str]] = []
    per_clip: list[dict[str, Any]] = []
    seconds = 0.0
    editable_ratios: list[float] = []
    all_editable_docs = 0
    total_docs = 0
    table_gt_clips = 0
    table_detected_clips = 0
    for row in rows:
        seconds += float(row.get("seconds", 0.0))
        if row.get("error"):
            errors.append({"id": row["key"], "error": row["error"]})
            per_clip.append({"id": row["key"], "error": row["error"]})
            continue
        eval_render.merge_acc(acc, row)
        headline = eval_render.finalize(row)
        editable_ratio = float(row.get("docx_editable_ratio", 0.0))
        editable_ratios.append(editable_ratio)
        total_docs += 1
        if row.get("docx_all_editable"):
            all_editable_docs += 1
        if int(row.get("cell_gt", 0)) > 0:
            table_gt_clips += 1
            if int(row.get("docx_tables", 0)) > 0:
                table_detected_clips += 1
        per_clip.append(
            {
                "id": row["key"],
                "group": row.get("group", ""),
                "char_recall": headline["char_recall"],
                "heading_f1": headline["heading"]["f1"],
                "list_f1": headline["list"]["f1"],
                "paragraph_f1": headline["paragraph"]["f1"],
                "table_cell_f1": headline["table_cell"]["f1"],
                "seconds": row.get("seconds", 0.0),
                "editable_ratio": editable_ratio,
            }
        )
    overall = eval_render.finalize(acc)
    overall["mean_editable_ratio"] = (
        round(sum(editable_ratios) / len(editable_ratios), 4) if editable_ratios else 0.0
    )
    overall["editable_document_rate"] = (
        round(all_editable_docs / total_docs, 4) if total_docs else 0.0
    )
    overall["table_detect_rate"] = (
        round(table_detected_clips / table_gt_clips, 4) if table_gt_clips else 0.0
    )
    overall["table_detect_clips"] = table_detected_clips
    overall["table_gt_clips"] = table_gt_clips
    groups = {
        name: sum(1 for row in rows if row.get("group") == name and not row.get("error"))
        for name in ("local", "public")
    }
    payload = {
        "schema": "p201-reflow-eval/v1",
        "generated": date.today().isoformat(),
        "corpus": "all-gt-clips",
        "group_clips": groups,
        "clips_total": len(tasks),
        "clips_ok": total_docs,
        "clips_error": len(errors),
        "errors": errors,
        "seconds": elapsed,
        "seconds_sum": round(seconds, 1),
        "out_dir": str(out_dir),
        "gt": str(gt_path.relative_to(ROOT)).replace("\\", "/"),
        "overall": overall,
        "per_clip": per_clip,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def _baseline_checks(
    overall: dict[str, Any], baseline: dict[str, Any]
) -> list[tuple[str, float, float, bool]]:
    thresholds = baseline.get("metrics", baseline.get("thresholds", {}))

    def value(key: str, default: float = 0.0) -> float:
        node: Any = thresholds
        for part in key.split("."):
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                return default
        return float(node) if isinstance(node, (int, float)) else default

    heading = overall["heading"]
    checks = [
        ("heading.f1", heading["f1"], value("heading.f1")),
        (
            "heading.level_acc_on_hit",
            heading["level_acc_on_hit"],
            value("heading.level_acc_on_hit"),
        ),
        ("list.f1", overall["list"]["f1"], value("list.f1")),
        ("paragraph.f1", overall["paragraph"]["f1"], value("paragraph.f1")),
        (
            "reading_order.kendall_tau",
            overall["reading_order"]["kendall_tau"],
            value("reading_order.kendall_tau"),
        ),
        ("table_cell.f1", overall["table_cell"]["f1"], value("table_cell.f1")),
        (
            "editable.mean_editable_ratio",
            overall["mean_editable_ratio"],
            value("editable.mean_editable_ratio"),
        ),
        (
            "editable.editable_document_rate",
            overall["editable_document_rate"],
            value("editable.editable_document_rate"),
        ),
    ]
    return [(name, actual, required, actual >= required) for name, actual, required in checks]


def build_report(payload: dict[str, Any], baseline: dict[str, Any]) -> str:
    overall = payload["overall"]
    heading = overall["heading"]
    listing = overall["list"]
    paragraph = overall["paragraph"]
    order = overall["reading_order"]
    table = overall["table_cell"]
    checks = _baseline_checks(overall, baseline)
    lines = [
        "# P2-01 可重排 Word（docx_reflow）结构评测（168 份有 GT 页切片）",
        "",
        f"- 生成日期：{payload['generated']}；切片：{payload['clips_ok']}/{payload['clips_total']} 成功（local {payload['group_clips']['local']} / public {payload['group_clips']['public']}），失败 {payload['clips_error']}；耗时 {payload['seconds']} s；产物目录 `{payload['out_dir']}`",
        f"- 伪真值：`{payload['gt']}`；对比基线：`docs/baselines/structure_baseline.json`（P1-07 同 168 份切片防回退下限；基线原文即注明是防回退下限，不是达标声明）",
        "- 评测对象是**真实写出的 .docx**：python-docx 解析 Heading 样式 / numPr / Caption / 普通段落 / 表格单元格，按 P1-08 同款 `compact`（NFKC+去空白）归一后，连续流与 GT 行流按字符对齐并复用 P1-07 `_finalize` 口径；可编辑性按 docx 是否含文本框/固定定位对象统计。",
        "- 口径说明：P2-01 交付物是可重排的连续 Word 流（无固定分页），因此把全部 GT 页行拼成全局行流做一次 `SequenceMatcher` 对齐，而不是像 P1-07 那样逐页对齐；其余计数逻辑与 P1-07/P1-08 相同（GT 行间加换行隔断以避免跨行伪匹配）。",
        "",
        "| 指标 | 结果 |",
        "|---|---|",
        f"| 字符召回 | {overall['char_recall'] * 100:.2f}% |",
        f"| 标题 F1 (P/R) | {heading['f1']:.4f} ({heading['precision']:.4f}/{heading['recall']:.4f}) |",
        f"| 标题层级准确率（命中内） | {heading['level_acc_on_hit']:.4f} |",
        f"| 列表 F1 (P/R) | {listing['f1']:.4f} ({listing['precision']:.4f}/{listing['recall']:.4f}) |",
        f"| 段落边界 F1 | {paragraph['f1']:.4f} |",
        f"| 阅读顺序 Kendall τ | {order['kendall_tau']:.4f} |",
        f"| 表格单元格 F1 (P/R) | {table['f1']:.4f} ({table['precision']:.4f}/{table['recall']:.4f}) |",
        f"| 表格单元格 CER | {table['cer']:.4f} |",
        f"| 表格检出率（GT 含表切片） | {overall.get('table_detect_rate', 0.0) * 100:.1f}% ({overall.get('table_detect_clips', 0)}/{overall.get('table_gt_clips', 0)}) |",
        f"| 平均可编辑块占比 | {overall['mean_editable_ratio']:.4f} |",
        f"| 整份可编辑文档占比 | {overall['editable_document_rate']:.4f} |",
        "",
        "## 对照 P1-07 基线",
        "",
        "| 指标 | 可重排 Word 结果 | P1-07 基线（防回退下限） | 判定 |",
        "|---|---:|---:|---|",
    ]
    for name, actual, required, ok in checks:
        lines.append(f"| {name} | {actual:.4f} | {required:.4f} | {'达标' if ok else '未达'} |")
    lines.append("")
    lines.append(f"- 判定：{sum(1 for *_, ok in checks if ok)}/{len(checks)} 项不低于 P1-07 基线。")
    if payload["errors"]:
        lines.append("")
        lines.append("**失败切片**：")
        for error in payload["errors"][:12]:
            lines.append(f"- `{error['id']}`：{error['error']}")
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="执行评测")
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--out-dir", type=Path, default=Path(r"E:\Temp\p201\eval_docx"))
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--baseline", type=Path, default=BASELINE_PATH)
    args = parser.parse_args(argv)
    if not args.run:
        parser.print_help()
        return 0
    payload = run(workers=args.workers, limit=args.limit, out_dir=args.out_dir, out_path=args.out)
    baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
    report = build_report(payload, baseline)
    args.report.write_text(report, encoding="utf-8")
    print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
