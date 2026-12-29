"""P1-07 结构评测与伪真值：六项结构指标、多源伪真值、基线与提交门禁。

评测范围：`tests/测试文件`（local，69 份）+ `tests/公开样本`（public，111 份）全部 PDF，每份按
均匀页码抽样至多 `--max-pages`（默认 8）页拼成“切片 PDF”，三方（Acrobat 导出 Word / Docling /
MinerU flash 档）与本文具的本工程链路处理同一份切片，页序一一对应。

伪真值（`docs/baselines/20261230_p107_structure_gt.json`）：
- 行池 = P1-04 版面判为 BODY/LIST/TITLE 的区域的源行（紧凑文本），GT 以行池为原子单元；
- 每行的角色（heading / list / body）与标题层级：至少两方投同一值才算 GT；
- 段落切点（同一 BODY/LIST 区域内相邻行）：至少两方给出一致 break / nobreak 才进 `valid`；
- 阅读顺序（同页不同区域行对）：至少两方在各自条目顺序上一致才进 `valid`，记录是否与行池顺序相反；
- 表格单元格：同一份切片里至少两方表格单元格集合（多重集，取各源最小计数）都有才算 GT。

六项指标（`--eval` 现场用仓库代码 + PDF 重算本工程预测，不依赖三方库）：
1. 标题识别 P/R/F1（行级）+ 层级准确率；2. 列表识别 P/R/F1；3. 段落切分边界 F1；
4. 阅读顺序 Kendall τ；5. 表格单元格 F1（`tools.eval_table_cer.cell_cer` 同款一对一贪心匹配）；
6. 可编辑块占比（沿用 `docs/baselines/docx_structure.json` 的 `mean_editable_ratio` /
   `editable_document_rate`，不现场重跑 Word 转换）。

典型流程：
    py -3.12 -m tools.eval_structure --collect --stage clips
    py -3.12 -m tools.eval_structure --collect --stage acrobat
    py -3.12 -m tools.eval_structure --collect --stage docling --workers 4
    py -3.12 -m tools.eval_structure --collect --stage mineru --workers 3
    py -3.12 -m tools.eval_structure --build-gt
    py -3.12 -m tools.eval_structure --eval --out docs/baselines/20261230_p107_eval.json
    py -3.12 -m tools.eval_structure --write-baseline
    py -3.12 -m tools.eval_structure --check
"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from tools.eval_paragraphs import _match_paragraph, paragraph_f1
from tools.eval_regions import LOCAL_TEST_DIR, PUBLIC_DIR
from tools.eval_table_cer import cell_cer
from tools.structure_sources import (
    ROLE_BODY,
    ROLE_HEADING,
    ROLE_LIST,
    SourceDoc,
    pool_clip,
    predict_clip,
    source_doc_from_dict,
)

ROOT = Path(__file__).resolve().parents[1]
GT_PATH = ROOT / "docs" / "baselines" / "20261230_p107_structure_gt.json"
EVAL_PATH = ROOT / "docs" / "baselines" / "20261230_p107_eval.json"
BASELINE_PATH = ROOT / "docs" / "baselines" / "structure_baseline.json"
DOCX_STRUCTURE_PATH = ROOT / "docs" / "baselines" / "docx_structure.json"
DEFAULT_WORK_DIR = Path(os.environ.get("P107_WORK_DIR", r"E:\Temp\p107\work"))
DEFAULT_MAX_PAGES = 8
DEFAULT_WORKERS = 6
SOURCES = ("acrobat", "docling", "mineru")
MATCH_WINDOW = 12000
ROLES3 = (ROLE_HEADING, ROLE_LIST, ROLE_BODY)
ROLE_NONE = "none"
SLACK = 0.002
SCHEMA_GT = "structure_pseudo_gt/v1"
SCHEMA_EVAL = "structure_eval/v1"
SCHEMA_BASELINE = "structure_baseline/v1"
# 脱敏：把 15 位及以上连续数字串（发票号/税号/身份证号等）替换为占位符；GT 入库前脱敏，
# 评分对齐时对 GT 与当前预测两侧对称应用同一替换，保证脱敏本身不改变任何指标。
_REDACT_NUM_RE = re.compile(r"\d{15,}")
REDACTED_NUM = "<REDACTED_NUM>"


def redact_numbers(text: str) -> str:
    """把 ≥15 位连续数字串替换为 `<REDACTED_NUM>`（与 P1-06 GT 脱敏同一口径）。"""
    return _REDACT_NUM_RE.sub(REDACTED_NUM, text)


# ---------------------------------------------------------------------------
# 语料、切片与采集
# ---------------------------------------------------------------------------


def corpus_pdfs() -> list[tuple[str, str, Path]]:
    """返回 [(group, id, path)]：local 在前、public 在后，组内按文件名排序。"""
    rows: list[tuple[str, str, Path]] = []
    for group, directory in (("local", LOCAL_TEST_DIR), ("public", PUBLIC_DIR)):
        for path in sorted(directory.glob("*.pdf"), key=lambda item: item.name):
            rows.append((group, f"{group}/{path.stem}", path))
    return rows


def sample_pages(page_count: int, max_pages: int) -> list[int]:
    """均匀抽样（含首页末页，0-based，升序去重）。"""
    if page_count <= 0:
        return []
    k = min(max_pages, page_count)
    if k == 1:
        return [0]
    return sorted({int(round(i * (page_count - 1) / (k - 1))) for i in range(k)})


def build_manifest(max_pages: int = DEFAULT_MAX_PAGES) -> dict[str, Any]:
    import pymupdf

    items: list[dict[str, Any]] = []
    for index, (group, doc_id, path) in enumerate(corpus_pdfs()):
        with pymupdf.open(str(path)) as document:
            page_count = int(document.page_count)
        pages = sample_pages(page_count, max_pages)
        items.append(
            {
                "index": index,
                "id": doc_id,
                "group": group,
                "name": path.name,
                "pdf": path.relative_to(ROOT).as_posix(),
                "page_count": page_count,
                "pages": pages,
                # 打不开/0 页的 PDF（如加密件）不生成切片，采集与评测阶段跳过
                "clip": f"clips/{index:03d}.pdf" if pages else None,
            }
        )
    return {"schema": "structure_clip_manifest/v1", "max_pages": max_pages, "items": items}


def apply_remap_pages(manifest: dict[str, Any], remap_pages: int) -> None:
    """自测口径：把每份样本的抽样页改成前 N 页（0..N-1）。"""
    import pymupdf

    for item in manifest["items"]:
        with pymupdf.open(str(ROOT / item["pdf"])) as source:
            count = min(remap_pages, int(source.page_count))
        item["pages"] = list(range(count))
    manifest["max_pages"] = remap_pages


def make_clips(work_dir: Path, manifest: dict[str, Any]) -> int:
    """把每份样本抽出的页拼成切片 PDF（已存在则跳过）。"""
    import pymupdf

    clips_dir = work_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    written = 0
    for item in manifest["items"]:
        if not item.get("clip"):
            continue
        target = work_dir / item["clip"]
        if target.exists():
            continue
        source = pymupdf.open(str(ROOT / item["pdf"]))
        try:
            clip = pymupdf.open()
            try:
                for pno in item["pages"]:
                    clip.insert_pdf(source, from_page=int(pno), to_page=int(pno))
                clip.save(str(target), garbage=3, deflate=True)
            finally:
                clip.close()
        finally:
            source.close()
        written += 1
    return written


def write_manifest(work_dir: Path, manifest: dict[str, Any]) -> None:
    work_dir.mkdir(parents=True, exist_ok=True)
    target = work_dir / "manifest.json"
    target.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")


def load_manifest(work_dir: Path) -> dict[str, Any]:
    return json.loads((work_dir / "manifest.json").read_text(encoding="utf-8"))


def _run_source_shards(source: str, work_dir: Path, workers: int) -> int:
    """并行启动 `workers` 个 `tools.structure_sources <source>` 分片子进程并等待完成。"""
    env = dict(os.environ)
    env["PYTHONNOUSERSITE"] = ""
    env.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
    procs: list[subprocess.Popen[Any]] = []
    for k in range(max(1, workers)):
        command = [
            sys.executable,
            "-m",
            "tools.structure_sources",
            source,
            "--work-dir",
            str(work_dir),
            "--shard",
            f"{k}/{max(1, workers)}",
        ]
        procs.append(
            subprocess.Popen(
                command,
                cwd=ROOT,
                env=env,
                stdout=None if workers == 1 else subprocess.DEVNULL,
                stderr=None if workers == 1 else subprocess.DEVNULL,
            )
        )
    codes = [proc.wait() for proc in procs]
    return 0 if all(code == 0 for code in codes) else 1


def collect_status(work_dir: Path) -> dict[str, Any]:
    manifest = load_manifest(work_dir)
    total = len(manifest["items"])
    usable = [item for item in manifest["items"] if item.get("clip")]
    total = len(usable)
    status: dict[str, Any] = {
        "clips_dir": str(work_dir / "clips"),
        "total": total,
        "skipped_no_pages": [item["id"] for item in manifest["items"] if not item.get("clip")],
    }
    for source in SOURCES:
        directory = work_dir / source
        ok = failed = 0
        failures: list[dict[str, str]] = []
        for item in usable:
            path = directory / f"{int(item['index']):03d}.json"
            if not path.exists():
                continue
            payload = json.loads(path.read_text(encoding="utf-8"))
            if payload.get("ok", True):
                ok += 1
            else:
                failed += 1
                failures.append(
                    {
                        "index": str(item["index"]),
                        "id": item["id"],
                        "error": payload.get("error", ""),
                    }
                )
        status[source] = {
            "ok": ok,
            "failed": failed,
            "missing": total - ok - failed,
            "failures": failures[:20],
        }
    return status


# ---------------------------------------------------------------------------
# 伪真值：来源对齐 → 投票
# ---------------------------------------------------------------------------


def build_clip_stream(
    page_texts: Sequence[Sequence[str]],
) -> tuple[str, list[tuple[int, int]], list[int]]:
    """把切片各页行池文本拼成全文流；返回 (stream, 每行 [start,end), 每个字符所属全局行号)。"""
    stream_parts: list[str] = []
    spans: list[tuple[int, int]] = []
    pos_line: list[int] = []
    offset = 0
    for texts in page_texts:
        for text in texts:
            gid = len(spans)
            spans.append((offset, offset + len(text)))
            pos_line.extend([gid] * len(text))
            stream_parts.append(text)
            offset += len(text)
    return "".join(stream_parts), spans, pos_line


def match_source_lines(
    items: Sequence[Any], stream: str, spans: Sequence[tuple[int, int]], pos_line: Sequence[int]
) -> list[int]:
    """把来源条目按单调游标匹配到行池；返回每个全局行归属的条目下标（-1 = 未被任一条目覆盖 ≥50%）。"""
    n_lines = len(spans)
    cover: list[dict[int, int]] = [defaultdict(int) for _ in range(n_lines)]
    cursor = 0
    for item_index, item in enumerate(items):
        text = getattr(item, "text", "")
        if len(text) < 3:
            continue
        found = _match_paragraph(text, stream, cursor, window=MATCH_WINDOW)
        if found is None:
            continue
        _start, end, intervals = found
        for a, b in intervals:
            if a >= b:
                continue
            gid = pos_line[a]
            pos = a
            while pos < b:
                gid = pos_line[pos]
                seg_end = min(b, spans[gid][1])
                if seg_end > pos:
                    cover[gid][item_index] += seg_end - pos
                pos = seg_end
        cursor = max(cursor, end)
    slots = [-1] * n_lines
    for gid in range(n_lines):
        if not cover[gid]:
            continue
        best_item, best_chars = max(cover[gid].items(), key=lambda kv: (kv[1], -kv[0]))
        length = spans[gid][1] - spans[gid][0]
        if length > 0 and best_chars / length >= 0.5:
            slots[gid] = best_item
    return slots


def _vote_role(votes: Counter[str]) -> str:
    for role in ROLES3:
        if votes[role] >= 2:
            return role
    return ROLE_NONE


def _vote_level(levels: Sequence[int]) -> int:
    counts = Counter(lv for lv in levels if lv > 0)
    for lv, cnt in counts.most_common():
        if cnt >= 2:
            return int(lv)
    return 0


def build_clip_gt(item: dict[str, Any], work_dir: Path) -> dict[str, Any]:
    """单份切片：行池 + 三方（至少两方一致的）角色 / 层级 / 切点 / 顺序 / 表格单元格。"""
    if not item.get("pages"):
        return {
            "id": item["id"],
            "group": item["group"],
            "pdf": item["pdf"],
            "pages_original": [],
            "sources": [],
            "pages": [],
            "table_cells": [],
        }
    pool = pool_clip(ROOT / item["pdf"], item["pages"])
    page_texts = [pg["lines"] for pg in pool]
    stream, spans, pos_line = build_clip_stream(page_texts)
    n_lines = len(spans)

    page_offsets: list[int] = []
    regions: list[int] = []
    for page in pool:
        page_offsets.append(len(regions))
        regions.extend(page["regions"])

    source_docs: dict[str, SourceDoc] = {}
    source_slots: dict[str, list[int]] = {}
    for source in SOURCES:
        path = work_dir / source / f"{int(item['index']):03d}.json"
        if not path.exists():
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        if payload.get("ok", True) is False:
            continue
        try:
            doc = source_doc_from_dict(payload)
        except ValueError:
            continue
        source_docs[source] = doc
        source_slots[source] = match_source_lines(doc.items, stream, spans, pos_line)

    # ---- 行角色与标题层级：≥2 方一致才入 GT ----
    roles: list[str] = []
    levels: list[int] = []
    for gid in range(n_lines):
        role_votes: Counter[str] = Counter()
        level_votes: list[int] = []
        for source, doc in source_docs.items():
            item_index = source_slots[source][gid]
            if item_index < 0:
                continue
            src_item = doc.items[item_index]
            role_votes[src_item.role] += 1
            if src_item.role == ROLE_HEADING and src_item.level > 0:
                level_votes.append(src_item.level)
        gt_role = _vote_role(role_votes)
        roles.append(gt_role)
        levels.append(_vote_level(level_votes) if gt_role == ROLE_HEADING else 0)

    # ---- 段落切点：同页同区域（BODY/LIST）相邻行，vote 一致且 ≥2 才进 valid ----
    para_valid: list[int] = []
    para_break: list[int] = []
    for gid in range(n_lines - 1):
        if _page_local(page_offsets, gid)[0] != _page_local(page_offsets, gid + 1)[0]:
            continue
        if regions[gid] != regions[gid + 1]:
            continue
        votes_break = votes_nobreak = 0
        for slots in source_slots.values():
            a, b = slots[gid], slots[gid + 1]
            if a < 0 or b < 0:
                continue
            if a == b:
                votes_nobreak += 1
            else:
                votes_break += 1
        if votes_break >= 2 or votes_nobreak >= 2:
            para_valid.append(gid)
            if votes_break >= 2:
                para_break.append(gid)

    # ---- 阅读顺序：同页、跨区域的行对，≥2 方条目先后一致 ----
    order_valid_by_page: dict[int, list[list[int]]] = defaultdict(list)
    order_disc_by_page: dict[int, list[list[int]]] = defaultdict(list)
    for page_no, texts in enumerate(page_texts):
        start = page_offsets[page_no]
        for x in range(len(texts)):
            for y in range(x + 1, len(texts)):
                a_gid, b_gid = start + x, start + y
                if regions[a_gid] == regions[b_gid]:
                    continue
                votes_ij = votes_ji = 0
                for slots in source_slots.values():
                    a, b = slots[a_gid], slots[b_gid]
                    if a < 0 or b < 0 or a == b:
                        continue
                    if a < b:
                        votes_ij += 1
                    else:
                        votes_ji += 1
                if votes_ij >= 2 or votes_ji >= 2:
                    order_valid_by_page[page_no].append([x, y])
                    if votes_ji >= 2:
                        order_disc_by_page[page_no].append([x, y])

    # ---- 表格单元格：多重集，≥2 方都有才算 GT，重数取有该格来源的最小计数 ----
    counters = [Counter(doc.table_cells) for doc in source_docs.values()]
    gt_cells: list[str] = []
    if len(counters) >= 2:
        keys: set[str] = set()
        for counter in counters:
            keys.update(counter.keys())
        for key in sorted(keys):
            present = [counter[key] for counter in counters if counter.get(key, 0) > 0]
            if len(present) >= 2:
                gt_cells.extend([key] * min(present))

    pages_payload: list[dict[str, Any]] = []
    for page_no, texts in enumerate(page_texts):
        if not texts:
            continue
        start = page_offsets[page_no]
        end = start + len(texts)
        pages_payload.append(
            {
                "page": page_no,
                "original_page": int(item["pages"][page_no]),
                "lines": list(texts),
                "regions": list(pool[page_no]["regions"]),
                "roles": roles[start:end],
                "levels": levels[start:end],
                "para_valid": [gid - start for gid in para_valid if start <= gid < end],
                "para_break": [gid - start for gid in para_break if start <= gid < end],
                "order_valid": order_valid_by_page.get(page_no, []),
                "order_discordant": order_disc_by_page.get(page_no, []),
            }
        )
    return {
        "id": item["id"],
        "group": item["group"],
        "pdf": item["pdf"],
        "pages_original": list(item["pages"]),
        "sources": sorted(source_docs),
        "pages": pages_payload,
        "table_cells": gt_cells,
    }


def _page_local(offsets: Sequence[int], gid: int) -> tuple[int, int]:
    """全局行号 → (页序号, 页内行号)。"""
    page = 0
    for idx, start in enumerate(offsets):
        if gid >= start:
            page = idx
        else:
            break
    return page, gid - offsets[page]


def summarize_gt(clips: Sequence[dict[str, Any]]) -> dict[str, Any]:
    role_counts: Counter[str] = Counter()
    source_counts: Counter[str] = Counter()
    n_pages = n_lines = n_para_valid = n_para_break = 0
    n_order_valid = n_order_disc = n_cells = 0
    for clip in clips:
        n_cells += len(clip.get("table_cells", []))
        for source in clip.get("sources", []):
            source_counts[source] += 1
        for page in clip["pages"]:
            n_pages += 1
            n_lines += len(page["lines"])
            role_counts.update(page["roles"])
            n_para_valid += len(page["para_valid"])
            n_para_break += len(page["para_break"])
            n_order_valid += len(page["order_valid"])
            n_order_disc += len(page["order_discordant"])
    return {
        "files": len(clips),
        "files_with_pages": sum(1 for clip in clips if clip["pages"]),
        "pages": n_pages,
        "lines": n_lines,
        "roles": dict(role_counts),
        "para_valid": n_para_valid,
        "para_break": n_para_break,
        "order_valid_pairs": n_order_valid,
        "order_discordant_pairs": n_order_disc,
        "table_cells": n_cells,
        "source_presence": dict(source_counts),
    }


def build_gt(work_dir: Path, gt_path: Path) -> dict[str, Any]:
    manifest = load_manifest(work_dir)
    clips = [build_clip_gt(item, work_dir) for item in manifest["items"]]
    stats = summarize_gt(clips)
    redacted_lines = redacted_cells = 0
    for clip in clips:
        cells = list(clip.get("table_cells", []))
        new_cells = [redact_numbers(cell) for cell in cells]
        redacted_cells += sum(1 for a, b in zip(cells, new_cells, strict=True) if a != b)
        clip["table_cells"] = new_cells
        for page in clip["pages"]:
            texts = page["lines"]
            new_texts = [redact_numbers(text) for text in texts]
            redacted_lines += sum(1 for a, b in zip(texts, new_texts, strict=True) if a != b)
            page["lines"] = new_texts
    payload = {
        "schema": SCHEMA_GT,
        "max_pages": manifest.get("max_pages"),
        "sources": list(SOURCES),
        "redaction": {
            "pattern": r"\d{15,}",
            "placeholder": REDACTED_NUM,
            "redacted_lines": redacted_lines,
            "redacted_cells": redacted_cells,
        },
        "stats": stats,
        "clips": clips,
    }
    gt_path.parent.mkdir(parents=True, exist_ok=True)
    gt_path.write_text(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8"
    )
    return payload


# ---------------------------------------------------------------------------
# 指标：现场重算本工程预测并与 GT 对齐评分
# ---------------------------------------------------------------------------


def _align_lines(gt_texts: Sequence[str], cur_texts: Sequence[str]) -> dict[int, int]:
    """GT 行 → 当前行池行号：文本序列等比例对齐（完全相同直接恒等映射）。

    GT 入库时已做数字脱敏，这里两侧对称套用 `redact_numbers` 后再比较，
    保证含长数字串的行仍能一一对齐。
    """
    gt_keys = [redact_numbers(text) for text in gt_texts]
    cur_keys = [redact_numbers(text) for text in cur_texts]
    if gt_keys == cur_keys:
        return {i: i for i in range(len(gt_keys))}
    matcher = difflib.SequenceMatcher(None, gt_keys, cur_keys, autojunk=False)
    mapping: dict[int, int] = {}
    for tag, i1, i2, j1, _j2 in matcher.get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                mapping[i1 + k] = j1 + k
    return mapping


def _cell_counts(truth: Sequence[str], predicted: Sequence[str]) -> dict[str, int]:
    from tools.eval_table_cer import informative_cell

    truth_list = [cell for cell in (redact_numbers(c) for c in truth) if informative_cell(cell)]
    predicted = [redact_numbers(c) for c in predicted]
    pred_ok = sum(1 for cell in predicted if informative_cell(cell))
    if not truth_list:
        return {"cell_tp": 0, "cell_gt": 0, "cell_pred": pred_ok, "cell_chars": 0, "cell_dist": 0}
    metrics = cell_cer(truth_list, list(predicted))
    tp = int(round(float(metrics["recall"]) * len(truth_list)))
    if float(metrics["precision"]) > 0:
        pred_n = int(round(tp / float(metrics["precision"])))
    else:
        pred_n = pred_ok
    chars = sum(len(cell) for cell in truth_list)
    dist = int(round(float(metrics["cer"]) * chars))
    return {
        "cell_tp": tp,
        "cell_gt": len(truth_list),
        "cell_pred": pred_n,
        "cell_chars": chars,
        "cell_dist": dist,
    }


def score_clip(gt_entry: dict[str, Any], pred: dict[str, Any]) -> dict[str, Any]:
    """把一份切片的 GT 与当前预测对比，返回可累加的计数（纯函数，便于单测）。"""
    out: dict[str, Any] = {
        "confusion": defaultdict(int),
        "level_denom": 0,
        "level_hit": 0,
        "heading_hit": 0,
        "level_hit_on_hit": 0,
        "para_tp": 0,
        "para_fp": 0,
        "para_fn": 0,
        "para_valid_total": 0,
        "order_valid": 0,
        "order_conc": 0,
        "cov_gt_lines": 0,
        "cov_aligned": 0,
        "cov_gt_role_lines": 0,
        "cov_pages": 0,
        "cov_page_lines_gt": 0,
        "cov_page_lines_aligned": 0,
        "cov_pages_all_aligned": 0,
    }
    pred_pages = pred["pages"]
    for gt_page in gt_entry["pages"]:
        ordinal = int(gt_page["page"])
        if ordinal < 0 or ordinal >= len(pred_pages):
            continue
        page = pred_pages[ordinal]
        gt_texts = gt_page["lines"]
        cur_texts = page["lines"]
        mapping = _align_lines(gt_texts, cur_texts)
        out["cov_gt_lines"] += len(gt_texts)
        out["cov_aligned"] += len(mapping)
        out["cov_pages"] += 1
        out["cov_page_lines_gt"] += len(gt_texts)
        out["cov_page_lines_aligned"] += len(mapping)
        if len(mapping) == len(gt_texts):
            out["cov_pages_all_aligned"] += 1

        gt_roles = gt_page["roles"]
        gt_levels = gt_page["levels"]
        pred_roles = page["roles"]
        pred_levels = page["levels"]
        for gi, ci in mapping.items():
            gt_role = gt_roles[gi]
            if gt_role not in ROLES3:
                continue
            out["cov_gt_role_lines"] += 1
            pred_role = pred_roles[ci] if ci < len(pred_roles) else ROLE_BODY
            out["confusion"][f"{gt_role}>{pred_role}"] += 1
            if gt_role == ROLE_HEADING and int(gt_levels[gi]) > 0:
                out["level_denom"] += 1
                if pred_role == ROLE_HEADING:
                    out["heading_hit"] += 1
                    if int(pred_levels[ci]) == int(gt_levels[gi]):
                        out["level_hit_on_hit"] += 1
                        out["level_hit"] += 1

        pred_breaks = {int(x) for x in page.get("breaks", [])}
        break_set = {int(x) for x in gt_page["para_break"]}
        valid_cur: set[int] = set()
        gt_breaks_cur: set[int] = set()
        for gi in gt_page["para_valid"]:
            gi = int(gi)
            ci, cj = mapping.get(gi), mapping.get(gi + 1)
            if ci is None or cj is None or cj != ci + 1:
                continue
            valid_cur.add(ci)
            if gi in break_set:
                gt_breaks_cur.add(ci)
        out["para_valid_total"] += len(valid_cur)
        result = paragraph_f1(pred_breaks, gt_breaks_cur, valid_cur)
        out["para_tp"] += int(result["tp"])
        out["para_fp"] += int(result["fp"])
        out["para_fn"] += int(result["fn"])

        disc = {(int(a), int(b)) for a, b in gt_page.get("order_discordant", [])}
        for pair in gt_page.get("order_valid", []):
            ga, gb = int(pair[0]), int(pair[1])
            ca, cb = mapping.get(ga), mapping.get(gb)
            if ca is None or cb is None:
                continue
            gt_dir = "ba" if (ga, gb) in disc else "ab"
            cur_dir = "ab" if ca < cb else "ba"
            out["order_valid"] += 1
            if cur_dir == gt_dir:
                out["order_conc"] += 1

    pred_cells = [cell for page in pred_pages for cell in page.get("table_cells", [])]
    out.update(_cell_counts(gt_entry.get("table_cells", []), pred_cells))
    out["confusion"] = dict(out["confusion"])
    return out


def _eval_clip_task(task: tuple[str, str, str, list[int], dict[str, Any]]) -> dict[str, Any]:
    key, group, pdf_rel, pages, gt_entry = task
    try:
        pred = predict_clip(ROOT / pdf_rel, pages)
        result = score_clip(gt_entry, pred)
        result["key"] = key
        result["group"] = group
        result["error"] = ""
        return result
    except Exception as error:  # noqa: BLE001 - 单份失败要落成错误记录并让门禁可见
        return {"key": key, "group": group, "error": f"{type(error).__name__}: {error}"[:400]}


def _blank_acc() -> dict[str, Any]:
    return {
        "confusion": defaultdict(int),
        "level_denom": 0,
        "level_hit": 0,
        "heading_hit": 0,
        "level_hit_on_hit": 0,
        "para_tp": 0,
        "para_fp": 0,
        "para_fn": 0,
        "para_valid_total": 0,
        "order_valid": 0,
        "order_conc": 0,
        "cov_gt_lines": 0,
        "cov_aligned": 0,
        "cov_gt_role_lines": 0,
        "cov_pages": 0,
        "cov_page_lines_gt": 0,
        "cov_page_lines_aligned": 0,
        "cov_pages_all_aligned": 0,
        "cell_tp": 0,
        "cell_gt": 0,
        "cell_pred": 0,
        "cell_chars": 0,
        "cell_dist": 0,
        "clips": 0,
        "clips_with_role": 0,
        "clips_with_order": 0,
        "clips_with_cells": 0,
    }


_DROP_KEYS = {"key", "group", "error"}


def merge_acc(acc: dict[str, Any], result: dict[str, Any]) -> None:
    conf = acc["confusion"]
    for name, value in result.get("confusion", {}).items():
        conf[name] += int(value)
    for name in acc:
        if name == "confusion":
            continue
        if name in _DROP_KEYS:
            continue
        acc[name] += int(result.get(name, 0))
    acc["clips"] += 1
    if int(result.get("cov_gt_role_lines", 0)) > 0:
        acc["clips_with_role"] += 1
    if int(result.get("order_valid", 0)) > 0:
        acc["clips_with_order"] += 1
    if int(result.get("cell_gt", 0)) > 0:
        acc["clips_with_cells"] += 1


def _prf(tp: int, fp: int, fn: int) -> dict[str, Any]:
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    return {
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "gt_count": tp + fn,
        "pred_count": tp + fp,
    }


def _role_block(conf: dict[str, int], role: str) -> dict[str, Any]:
    tp = conf.get(f"{role}>{role}", 0)
    fp = sum(v for k, v in conf.items() if k.endswith(f">{role}") and k != f"{role}>{role}")
    fn = sum(v for k, v in conf.items() if k.startswith(f"{role}>") and k != f"{role}>{role}")
    return _prf(tp, fp, fn)


def _finalize(acc: dict[str, Any]) -> dict[str, Any]:
    conf = acc["confusion"]
    denom = acc["level_denom"]
    hits = acc["heading_hit"]
    heading = _role_block(conf, ROLE_HEADING)
    heading["level_gt_lines"] = denom
    heading["heading_hits"] = hits
    heading["level_acc"] = round(acc["level_hit"] / denom, 4) if denom else 0.0
    heading["level_acc_on_hit"] = round(acc["level_hit_on_hit"] / hits, 4) if hits else 0.0
    paragraph = _prf(acc["para_tp"], acc["para_fp"], acc["para_fn"])
    paragraph["valid_boundaries"] = acc["para_valid_total"]
    pairs = acc["order_valid"]
    concordant = acc["order_conc"]
    discordant = pairs - concordant
    order = {
        "pairs": pairs,
        "concordant": concordant,
        "discordant": discordant,
        "concordance": round(concordant / pairs, 4) if pairs else 0.0,
        "kendall_tau": round((concordant - discordant) / pairs, 4) if pairs else 0.0,
    }
    cell_gt = acc["cell_gt"]
    cell_pred = acc["cell_pred"]
    cell_tp = acc["cell_tp"]
    cell_p = cell_tp / cell_pred if cell_pred else (1.0 if cell_gt == 0 else 0.0)
    cell_r = cell_tp / cell_gt if cell_gt else 1.0
    cell_f1 = 2 * cell_p * cell_r / (cell_p + cell_r) if (cell_p + cell_r) else 0.0
    table = {
        "precision": round(cell_p, 4),
        "recall": round(cell_r, 4),
        "f1": round(cell_f1, 4),
        "cer": round(acc["cell_dist"] / acc["cell_chars"], 4) if acc["cell_chars"] else 0.0,
        "tp": cell_tp,
        "gt_cells": cell_gt,
        "pred_cells": cell_pred,
        "chars": acc["cell_chars"],
    }
    coverage = {
        "clips": acc["clips"],
        "clips_with_role": acc["clips_with_role"],
        "clips_with_order": acc["clips_with_order"],
        "clips_with_cells": acc["clips_with_cells"],
        "gt_pages": acc["cov_pages"],
        "gt_lines": acc["cov_gt_lines"],
        "aligned_lines": acc["cov_aligned"],
        "line_alignment_rate": round(acc["cov_aligned"] / acc["cov_gt_lines"], 6)
        if acc["cov_gt_lines"]
        else 0.0,
        "page_alignment_rate": round(acc["cov_pages_all_aligned"] / acc["cov_pages"], 4)
        if acc["cov_pages"]
        else 0.0,
        "gt_role_lines": acc["cov_gt_role_lines"],
    }
    return {
        "heading": heading,
        "list": _role_block(conf, ROLE_LIST),
        "body": _role_block(conf, ROLE_BODY),
        "paragraph": paragraph,
        "reading_order": order,
        "table_cell": table,
        "coverage": coverage,
    }


def aggregate_clip_results(results: Sequence[dict[str, Any]]) -> dict[str, Any]:
    total = _blank_acc()
    groups = {"local": _blank_acc(), "public": _blank_acc()}
    errors: list[dict[str, str]] = []
    for result in results:
        if result.get("error"):
            errors.append({"key": str(result.get("key")), "error": str(result["error"])})
            continue
        merge_acc(total, result)
        group = str(result.get("group", ""))
        if group in groups:
            merge_acc(groups[group], result)
    return {
        "overall": _finalize(total),
        "local": _finalize(groups["local"]),
        "public": _finalize(groups["public"]),
        "errors": errors,
    }


def _run_tasks(
    tasks: Sequence[tuple[str, str, str, list[int], dict[str, Any]]], workers: int
) -> list[dict[str, Any]]:
    if workers <= 1 or len(tasks) <= 1:
        return [_eval_clip_task(task) for task in tasks]
    with ProcessPoolExecutor(max_workers=max(1, min(workers, os.cpu_count() or 1))) as pool:
        return list(pool.map(_eval_clip_task, tasks, chunksize=2))


def _editable_metrics() -> dict[str, Any]:
    if not DOCX_STRUCTURE_PATH.is_file():
        return {}
    payload = json.loads(DOCX_STRUCTURE_PATH.read_text(encoding="utf-8"))
    summary = payload.get("summary", {})
    return {
        "mean_editable_ratio": float(summary.get("mean_editable_ratio", 0.0)),
        "editable_document_rate": float(summary.get("editable_document_rate", 0.0)),
        "documents": int(summary.get("documents", summary.get("total", 0)) or 0),
        "source": "docs/baselines/docx_structure.json",
    }


def run_evaluation(gt_data: dict[str, Any], *, workers: int = DEFAULT_WORKERS) -> dict[str, Any]:
    tasks = [
        (
            str(entry["id"]),
            str(entry["group"]),
            str(entry["pdf"]),
            [int(x) for x in entry["pages_original"]],
            entry,
        )
        for entry in gt_data["clips"]
        if entry.get("pages_original") and entry.get("pages")
    ]
    results = _run_tasks(tasks, workers)
    aggregated = aggregate_clip_results(results)
    aggregated["overall"]["editable"] = _editable_metrics()
    aggregated["local"]["editable"] = _editable_metrics()
    aggregated["public"]["editable"] = _editable_metrics()
    return aggregated


_METRIC_PATHS: dict[str, tuple[str, str]] = {
    "heading_precision": ("heading", "precision"),
    "heading_recall": ("heading", "recall"),
    "heading_f1": ("heading", "f1"),
    "heading_level_acc": ("heading", "level_acc"),
    "heading_level_acc_on_hit": ("heading", "level_acc_on_hit"),
    "list_precision": ("list", "precision"),
    "list_recall": ("list", "recall"),
    "list_f1": ("list", "f1"),
    "paragraph_precision": ("paragraph", "precision"),
    "paragraph_recall": ("paragraph", "recall"),
    "paragraph_f1": ("paragraph", "f1"),
    "reading_order_kendall_tau": ("reading_order", "kendall_tau"),
    "reading_order_concordance": ("reading_order", "concordance"),
    "table_cell_precision": ("table_cell", "precision"),
    "table_cell_recall": ("table_cell", "recall"),
    "table_cell_f1": ("table_cell", "f1"),
    "mean_editable_ratio": ("editable", "mean_editable_ratio"),
    "editable_document_rate": ("editable", "editable_document_rate"),
    "line_alignment_rate": ("coverage", "line_alignment_rate"),
}
THRESHOLD_KEYS: tuple[str, ...] = (
    "heading_f1",
    "heading_level_acc_on_hit",
    "list_f1",
    "paragraph_f1",
    "reading_order_kendall_tau",
    "table_cell_f1",
    "mean_editable_ratio",
    "editable_document_rate",
    "line_alignment_rate",
)
MIN_COUNT_KEYS: tuple[str, ...] = ("min_gt_files", "min_gt_pages")


def metric_value(overall: dict[str, Any], key: str) -> float | None:
    path = _METRIC_PATHS.get(key)
    if path is None:
        return None
    section, field = path
    block = overall.get(section)
    if not isinstance(block, dict) or field not in block or block[field] is None:
        return None
    return float(block[field])


def derive_thresholds(overall: dict[str, Any]) -> dict[str, float | int]:
    thresholds: dict[str, float | int] = {}
    for key in THRESHOLD_KEYS:
        value = metric_value(overall, key)
        if value is not None:
            thresholds[key] = round(max(0.0, value - SLACK), 4)
    coverage = overall.get("coverage", {})
    thresholds["min_gt_files"] = int(coverage.get("clips", 0))
    thresholds["min_gt_pages"] = int(coverage.get("gt_pages", 0))
    return thresholds


def failed_rules(
    overall: dict[str, Any], thresholds: dict[str, Any]
) -> list[tuple[str, float, float]]:
    """逐项比较阈值，返回未通过规则 [(key, actual, required)]。"""
    failed: list[tuple[str, float, float]] = []
    coverage = overall.get("coverage", {})
    for key, required in thresholds.items():
        if key in MIN_COUNT_KEYS:
            actual = float(coverage.get("clips" if key == "min_gt_files" else "gt_pages", 0))
            if actual < float(required):
                failed.append((key, actual, float(required)))
            continue
        value = metric_value(overall, key)
        if value is None:
            failed.append((key, float("nan"), float(required)))
            continue
        if value + 1e-9 < float(required):
            failed.append((key, value, float(required)))
    return failed


# ---------------------------------------------------------------------------
# 基线、门禁与抽检图
# ---------------------------------------------------------------------------


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _git_head() -> str:
    try:
        completed = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return completed.stdout.strip() if completed.returncode == 0 else ""


def write_baseline(
    eval_payload: dict[str, Any], gt_path: Path, baseline_path: Path
) -> dict[str, Any]:
    overall = eval_payload["metrics"]["overall"]
    payload = {
        "schema": SCHEMA_BASELINE,
        "tool": "eval_structure",
        "generated": eval_payload.get("generated", ""),
        "git_head": _git_head(),
        "gt_path": _display_path(gt_path),
        "gt_sha256": _sha256_file(gt_path),
        "metrics": {
            "heading": overall.get("heading", {}),
            "list": overall.get("list", {}),
            "paragraph": overall.get("paragraph", {}),
            "reading_order": overall.get("reading_order", {}),
            "table_cell": overall.get("table_cell", {}),
            "editable": overall.get("editable", {}),
            "coverage": overall.get("coverage", {}),
        },
        "thresholds": derive_thresholds(overall),
    }
    baseline_path.parent.mkdir(parents=True, exist_ok=True)
    baseline_path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return payload


def check_baseline(
    baseline_path: Path,
    gt_path: Path,
    *,
    workers: int = DEFAULT_WORKERS,
    evaluator: Any = None,
    verbose: bool = True,
) -> tuple[int, list[str]]:
    """提交门禁：校验基线/GT 一致性与 GT 覆盖下限，再现场重算指标并逐项比对阈值。"""
    problems: list[str] = []
    if not baseline_path.is_file():
        problems.append(f"缺少结构基线：{baseline_path}")
    if not gt_path.is_file():
        problems.append(f"缺少结构伪真值：{gt_path}")
    if problems:
        if verbose:
            print("结构门禁失败：\n- " + "\n- ".join(problems))
        return 1, problems
    baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
    if baseline.get("schema") != SCHEMA_BASELINE:
        problems.append(f"基线 schema 不符：{baseline.get('schema')}")
    sha_now = _sha256_file(gt_path)
    if baseline.get("gt_sha256") and baseline["gt_sha256"] != sha_now:
        problems.append("结构伪真值已变化而基线未更新，请重跑 --eval 与 --write-baseline")
    gt_data = json.loads(gt_path.read_text(encoding="utf-8"))
    if gt_data.get("schema") != SCHEMA_GT:
        problems.append(f"GT schema 不符：{gt_data.get('schema')}")
    if problems:
        if verbose:
            print("结构门禁失败：\n- " + "\n- ".join(problems))
        return 1, problems
    runner = evaluator or (lambda data: run_evaluation(data, workers=workers))
    aggregated = runner(gt_data)
    overall = aggregated["overall"]
    thresholds = baseline.get("thresholds", {})
    failed = failed_rules(overall, thresholds)
    for error in aggregated.get("errors", []):
        problems.append(f"评测失败 {error.get('key')}: {error.get('error')}")
    for key, actual, required in failed:
        problems.append(f"{key}: {actual:.4f} < 要求 {required:.4f}")
    if verbose:
        for key, required in thresholds.items():
            actual = (
                float(
                    overall.get("coverage", {}).get(
                        "clips" if key == "min_gt_files" else "gt_pages", 0
                    )
                )
                if key in MIN_COUNT_KEYS
                else metric_value(overall, key)
            )
            mark = "PASS" if all(key != f[0] for f in failed) else "FAIL"
            value = float("nan") if actual is None else float(actual)
            print(f"[{mark}] {key}: {value:.4f}（要求 >= {float(required):.4f}）")
        cov = overall.get("coverage", {})
        print(
            f"[INFO] 评测切片 {cov.get('clips', 0)} 份 / GT 页 {cov.get('gt_pages', 0)} / "
            f"GT 行 {cov.get('gt_lines', 0)}（对齐率 {cov.get('line_alignment_rate', 0):.4f}）"
        )
        if problems:
            print("\n结构门禁失败：")
            for problem in problems:
                print(f"- {problem}")
        else:
            print("\n结构门禁通过。")
    return (1 if problems else 0), problems


def render_audit(
    gt_data: dict[str, Any],
    *,
    seed: int = 20261230,
    fraction: float = 0.1,
    out_dir: Path,
    min_lines: int = 8,
) -> dict[str, Any]:
    """按固定种子从 GT 页中抽 `fraction` 渲染叠加图：红框=GT 标题、蓝框=GT 列表、红刻=GT 断段、灰刻=valid 不断。"""
    import random

    from PIL import Image, ImageDraw

    from tools.structure_sources import _open_layout

    candidates: list[tuple[int, int]] = []
    for clip_index, clip in enumerate(gt_data["clips"]):
        for page in clip["pages"]:
            if len(page["lines"]) >= min_lines:
                candidates.append((clip_index, int(page["page"])))
    rng = random.Random(seed)
    sample_size = max(1, int(round(len(candidates) * fraction)))
    sample = sorted(rng.sample(candidates, min(sample_size, len(candidates))))
    out_dir.mkdir(parents=True, exist_ok=True)

    by_clip: dict[int, list[int]] = defaultdict(list)
    for clip_index, page_no in sample:
        by_clip[clip_index].append(page_no)

    records: list[dict[str, Any]] = []
    for clip_index, page_nos in sorted(by_clip.items()):
        clip = gt_data["clips"][clip_index]
        pages_original = [int(x) for x in clip["pages_original"]]
        gt_pages = {int(p["page"]): p for p in clip["pages"]}
        document, layout_pages, raw_objs, _outline = _open_layout(
            ROOT / clip["pdf"], pages_original
        )
        try:
            for page_no in page_nos:
                gt_page = gt_pages.get(page_no)
                if gt_page is None:
                    continue
                scale = 100 / 72.0
                pix = raw_objs[page_no].get_pixmap(dpi=100, alpha=False)
                image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                draw = ImageDraw.Draw(image)
                boxes: list[Any] = []
                for region in layout_pages[page_no].regions:
                    if region.type.value in ("body", "list", "title"):
                        boxes.extend(line.box for line in region.lines)
                roles = gt_page["roles"]
                levels = gt_page["levels"]
                for gi, role in enumerate(roles):
                    if gi >= len(boxes) or boxes[gi] is None:
                        continue
                    box = boxes[gi]
                    rect = [box.x0 * scale, box.y0 * scale, box.x1 * scale, box.y1 * scale]
                    if role == ROLE_HEADING:
                        draw.rectangle(rect, outline=(220, 38, 38), width=2)
                        draw.text(
                            (rect[0] + 2, max(1.0, rect[1] - 12)),
                            f"H{levels[gi]}",
                            fill=(220, 38, 38),
                        )
                    elif role == ROLE_LIST:
                        draw.rectangle(rect, outline=(37, 99, 235), width=2)
                        draw.text((rect[0] + 2, max(1.0, rect[1] - 12)), "L", fill=(37, 99, 235))
                break_set = {int(x) for x in gt_page["para_break"]}
                for gi in gt_page["para_valid"]:
                    gi = int(gi)
                    if gi + 1 >= len(boxes) or boxes[gi] is None or boxes[gi + 1] is None:
                        continue
                    lower = boxes[gi + 1]
                    y = (lower.y0 - 1.5) * scale
                    x0 = max(0.0, boxes[gi].x0 * scale - 18.0)
                    color = (220, 38, 38) if gi in break_set else (150, 150, 150)
                    draw.line([(x0, y), (x0 + 14, y)], fill=color, width=3)
                name = f"{clip_index:03d}_p{page_no}.png"
                image.save(out_dir / name)
                records.append(
                    {
                        "clip": clip["id"],
                        "clip_index": clip_index,
                        "page": page_no,
                        "original_page": int(gt_page["original_page"]),
                        "png": name,
                        "lines": len(gt_page["lines"]),
                        "headings": sum(1 for r in roles if r == ROLE_HEADING),
                        "lists": sum(1 for r in roles if r == ROLE_LIST),
                        "para_valid": len(gt_page["para_valid"]),
                        "para_break": len(break_set),
                    }
                )
        finally:
            document.close()
    manifest = {
        "tool": "eval_structure --render-audit",
        "seed": seed,
        "fraction": fraction,
        "candidates": len(candidates),
        "sampled": len(records),
        "pages": records,
    }
    (out_dir / "audit_sample.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    return manifest


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--collect", action="store_true", help="采集阶段（见 --stage）")
    parser.add_argument(
        "--stage",
        default="clips",
        choices=("clips", "acrobat", "docling", "mineru", "status"),
    )
    parser.add_argument("--build-gt", action="store_true")
    parser.add_argument("--eval", action="store_true")
    parser.add_argument("--write-baseline", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--render-audit", action="store_true")
    parser.add_argument("--work-dir", type=Path, default=DEFAULT_WORK_DIR)
    parser.add_argument("--max-pages", type=int, default=DEFAULT_MAX_PAGES)
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--gt", type=Path, default=GT_PATH)
    parser.add_argument("--baseline", type=Path, default=BASELINE_PATH)
    parser.add_argument(
        "--ids", default=None, help="自测：只保留 id 含任一关键词的样本（逗号分隔）"
    )
    parser.add_argument(
        "--remap-pages", type=int, default=None, help="自测：每份只取前 N 页重建切片"
    )
    parser.add_argument("--seed", type=int, default=20261230)
    parser.add_argument("--fraction", type=float, default=0.1)
    parser.add_argument("--audit-dir", type=Path, default=Path(r"E:\Temp\p107\audit"))
    args = parser.parse_args(argv)

    if args.collect:
        if args.stage == "status":
            print(json.dumps(collect_status(args.work_dir), ensure_ascii=False, indent=1))
            return 0
        if args.stage == "clips":
            manifest = build_manifest(args.max_pages)
            if args.ids:
                keys = [k for k in args.ids.split(",") if k]
                manifest["items"] = [
                    it for it in manifest["items"] if any(k in it["id"] for k in keys)
                ]
            if args.remap_pages is not None:
                apply_remap_pages(manifest, args.remap_pages)
            write_manifest(args.work_dir, manifest)
            written = make_clips(args.work_dir, manifest)
            print(
                f"切片：{len(manifest['items'])} 份，新写 {written} 份 → {args.work_dir / 'clips'}"
            )
            return 0
        return _run_source_shards(args.stage, args.work_dir, args.workers)

    if args.build_gt:
        payload = build_gt(args.work_dir, args.gt)
        print(json.dumps(payload["stats"], ensure_ascii=False, indent=1))
        print(f"GT 已写入：{args.gt}")
        return 0

    if args.eval:
        gt_data = json.loads(args.gt.read_text(encoding="utf-8"))
        aggregated = run_evaluation(gt_data, workers=args.workers)
        out_path = args.out or EVAL_PATH
        payload = {
            "tool": "eval_structure",
            "schema": SCHEMA_EVAL,
            "generated": _today(),
            "gt_path": _display_path(args.gt),
            "gt_sha256": _sha256_file(args.gt),
            "max_pages": gt_data.get("max_pages"),
            "metrics": aggregated,
        }
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        overall = aggregated["overall"]
        print(
            json.dumps(
                {k: overall[k] for k in overall if k != "editable"}, ensure_ascii=False, indent=1
            )
        )
        print(f"评估已写入：{out_path}")
        return 0

    if args.write_baseline:
        eval_path = args.out or EVAL_PATH
        eval_payload = json.loads(eval_path.read_text(encoding="utf-8"))
        payload = write_baseline(eval_payload, args.gt, args.baseline)
        print(json.dumps(payload["thresholds"], ensure_ascii=False, indent=1))
        print(f"基线已写入：{args.baseline}")
        return 0

    if args.render_audit:
        gt_data = json.loads(args.gt.read_text(encoding="utf-8"))
        manifest = render_audit(
            gt_data, seed=args.seed, fraction=args.fraction, out_dir=args.audit_dir
        )
        print(f"抽检页 {manifest['sampled']}/{manifest['candidates']} → {args.audit_dir}")
        return 0

    if args.check:
        code, _problems = check_baseline(args.baseline, args.gt, workers=args.workers)
        return code

    parser.print_help()
    return 0


def _display_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def _today() -> str:
    import datetime

    return datetime.date.today().isoformat()


if __name__ == "__main__":
    raise SystemExit(main())
