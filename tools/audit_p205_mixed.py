"""P2-05 自动模式产物形态审计：69 份测试文件 PDF→Word。

逐文件用独立子进程调用生产转换器（自动模式），记录转换器上报的 ArtifactInfo，
再独立解析最终 DOCX 的正文/文本框段落分布，核对：
1. 整份文字都在文本框（kind=fixed）的文件数是否低于 10%；
2. 上报的产物形态字段是否与文档实际结构一致。

用法：
    py -3.12 tools/audit_p205_mixed.py --workers 4
    py -3.12 tools/audit_p205_mixed.py --only 002,003,035
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKER = ROOT / "tools" / "audit_p205_worker.py"
CORPUS = ROOT / "tests" / "测试文件"
DEFAULT_OUT_DIR = Path(r"E:\zwl\p201_eval\audit_p205")
DEFAULT_JSON = ROOT / "docs" / "baselines" / "20270101_p205_audit.json"
DEFAULT_MD = ROOT / "docs" / "baselines" / "20270101_p205_audit.md"
WHOLE_TEXTBOX_RATIO = 0.95


def _expected_kind(stats: dict, images: int) -> str:
    if stats["chars"] == 0:
        return "raster" if images else "empty"
    if stats["textboxes"] == 0:
        return "reflow"
    body = stats["body_paragraphs"]
    if body == 0:
        return "fixed"
    textbox = stats["textbox_paragraphs"]
    total = body + textbox
    if total and textbox / total >= WHOLE_TEXTBOX_RATIO:
        return "fixed"
    return "mixed"


def _worker_env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONNOUSERSITE"] = ""
    env["PYTHONPATH"] = str(ROOT)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _run_one(idx: str, src: Path, out_dir: Path, timeout: int) -> dict:
    out = out_dir / f"{idx}.docx"
    result_path = out.with_suffix(out.suffix + ".result.json")
    log_path = out_dir.parent / "logs" / f"{idx}.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    timed_out = False
    if not (out.is_file() and result_path.is_file()):
        cmd = [
            sys.executable,
            str(WORKER),
            "--src",
            str(src),
            "--out",
            str(out),
        ]
        with log_path.open("w", encoding="utf-8", errors="replace") as handle:
            proc = subprocess.Popen(
                cmd,
                stdout=handle,
                stderr=subprocess.STDOUT,
                env=_worker_env(),
                cwd=str(ROOT),
            )
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                proc.kill()
                proc.wait(timeout=30)
    else:
        proc = None
    elapsed = round(time.perf_counter() - started, 2)
    payload: dict = {"ok": False, "error": "未生成结果", "artifact": None}
    if timed_out:
        payload = {"ok": False, "error": f"超时>{timeout}s", "artifact": None}
    elif result_path.is_file():
        try:
            payload = json.loads(result_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            payload = {"ok": False, "error": f"结果解析失败: {exc}", "artifact": None}

    row = {
        "idx": idx,
        "name": src.name,
        "ok": bool(payload.get("ok")) and out.is_file(),
        "error": payload.get("error"),
        "elapsed_sec": payload.get("elapsed_sec", elapsed),
        "artifact": payload.get("artifact"),
    }
    if row["ok"]:
        from convert_tool.infrastructure.converters.docx_structure import (
            artifact_info_from_docx,
            inspect_docx,
        )

        stats = inspect_docx(out)
        reported = artifact_info_from_docx(out)
        expected = _expected_kind(stats, stats["images"])
        text_paragraphs = stats["body_paragraphs"] + stats["textbox_paragraphs"]
        textbox_ratio = (
            stats["textbox_paragraphs"] / text_paragraphs if text_paragraphs else None
        )
        row.update(
            {
                "kind": stats["kind"],
                "expected_kind": expected,
                "artifact_kind": reported.kind if reported else None,
                "worker_artifact_kind": (row.get("artifact") or {}).get("kind"),
                "kind_consistent": (
                    stats["kind"] == expected
                    and reported is not None
                    and reported.kind == stats["kind"]
                    and (row.get("artifact") or {}).get("kind") == stats["kind"]
                ),
                "whole_textbox": stats["kind"] == "fixed",
                "body_paragraphs": stats["body_paragraphs"],
                "textbox_paragraphs": stats["textbox_paragraphs"],
                "textboxes": stats["textboxes"],
                "textbox_ratio": textbox_ratio,
                "chars": stats["chars"],
                "tables": stats["tables"],
            }
        )
    return row


def _write_report(rows: list[dict], out_dir: Path, json_path: Path, md_path: Path) -> None:
    rows = sorted(rows, key=lambda row: row["idx"])
    total = len(rows)
    ok_rows = [row for row in rows if row["ok"]]
    failed = [row for row in rows if not row["ok"]]
    kinds = Counter(row["kind"] for row in ok_rows)
    whole_textbox = sum(1 for row in ok_rows if row.get("whole_textbox"))
    inconsistent = [row for row in ok_rows if not row.get("kind_consistent")]
    summary = {
        "documents": total,
        "ok": len(ok_rows),
        "failed": len(failed),
        "whole_textbox_files": whole_textbox,
        "whole_textbox_rate_of_all": round(whole_textbox / total, 4) if total else None,
        "whole_textbox_rate_of_ok": round(whole_textbox / len(ok_rows), 4) if ok_rows else None,
        "kind_consistent": len(ok_rows) - len(inconsistent),
        "kind_inconsistent": len(inconsistent),
        "kinds": dict(kinds),
        "acceptance_whole_textbox_below_10pct": whole_textbox < 0.10 * total,
        "acceptance_kind_consistent": not inconsistent,
        "failed_files": [
            {"idx": row["idx"], "name": row["name"], "error": row["error"]}
            for row in failed
        ],
        "inconsistent_files": [
            {
                "idx": row["idx"],
                "kind": row.get("kind"),
                "expected": row.get("expected_kind"),
                "artifact": row.get("artifact_kind"),
            }
            for row in inconsistent
        ],
    }
    json_path.write_text(
        json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    lines = [
        "# P2-05 自动模式产物形态审计（69 份测试文件）",
        "",
        f"- 样本总数：{total}，成功：{len(ok_rows)}，失败：{len(failed)}",
        f"- 整份文字都在文本框（kind=fixed）：**{whole_textbox} / {total}**"
        f"（{summary['whole_textbox_rate_of_all']:.1%}），目标 < 10%",
        f"- 产物形态字段与实际一致：**{len(ok_rows) - len(inconsistent)} / {len(ok_rows)}**",
        f"- 形态分布：{dict(kinds)}",
        f"- 产物目录：`{out_dir}`",
        "",
        "## 逐文件结果",
        "",
        "| # | 文件 | 结果 | 形态 | 上报一致 | 正文段 | 文本框段 | 文本框比 | 字符 | 表格 | 耗时 |",
        "|---|---|---|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        ratio = row.get("textbox_ratio")
        ratio_text = "—" if ratio is None else f"{ratio:.3f}"
        lines.append(
            f"| {row['idx']} | {row['name']} | "
            f"{'成功' if row['ok'] else '失败: ' + str(row.get('error'))[:40]} | "
            f"{row.get('kind', '—')} | "
            f"{'是' if row.get('kind_consistent') else '否'} | "
            f"{row.get('body_paragraphs', '—')} | {row.get('textbox_paragraphs', '—')} | "
            f"{ratio_text} | {row.get('chars', '—')} | {row.get('tables', '—')} | "
            f"{row.get('elapsed_sec', '—')}s |"
        )
    lines += [
        "",
        "## 口径",
        "",
        "- 审计通过生产转换器自动模式（`layout=None`）逐文件独立子进程转换。",
        "- 整份文本框：最终 DOCX 有文字且文本框段落占全部文字段落 ≥95%（或正文段为 0）。",
        "- 产物形态字段取自转换结束上报的 `ArtifactInfo.kind`，并与独立解析最终 DOCX 的预期形态比对。",
    ]
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--only", default="")
    parser.add_argument("--timeout", type=int, default=2400)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--json", type=Path, default=DEFAULT_JSON)
    parser.add_argument("--report", type=Path, default=DEFAULT_MD)
    args = parser.parse_args()

    pdfs = sorted(CORPUS.glob("*.pdf"))
    index_by_name = {f"{index + 1:03d}": pdf for index, pdf in enumerate(pdfs)}
    only = {item.strip() for item in args.only.split(",") if item.strip()}
    order = [idx for idx in sorted(index_by_name) if not only or idx in only]
    ours = args.out_dir / "ours"
    ours.mkdir(parents=True, exist_ok=True)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    print(f"审计 {len(order)} 份，并行 {args.workers}，输出 {ours}", flush=True)

    rows_by_idx: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = {
            pool.submit(_run_one, idx, index_by_name[idx], ours, args.timeout): idx
            for idx in order
        }
        for future in as_completed(futures):
            idx = futures[future]
            try:
                row = future.result()
            except Exception as exc:  # noqa: BLE001
                row = {
                    "idx": idx,
                    "name": index_by_name[idx].name,
                    "ok": False,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            rows_by_idx[idx] = row
            print(
                f"[{idx}] ok={row['ok']} kind={row.get('kind')} "
                f"body={row.get('body_paragraphs')} textbox={row.get('textbox_paragraphs')} "
                f"consistent={row.get('kind_consistent')} {row.get('elapsed_sec')}s",
                flush=True,
            )

    # 只跑子集时合并已有全量报告，避免 --only 覆盖完整台账。
    if only and args.json.is_file():
        existing = json.loads(args.json.read_text(encoding="utf-8")).get("rows", [])
        for row in existing:
            rows_by_idx.setdefault(row["idx"], row)
    rows = [rows_by_idx[idx] for idx in sorted(rows_by_idx)]
    _write_report(rows, ours, args.json, args.report)
    summary_rows = [row for row in rows if row.get("ok")]
    whole = sum(1 for row in summary_rows if row.get("whole_textbox"))
    bad = sum(1 for row in summary_rows if not row.get("kind_consistent"))
    print(
        f"完成：成功 {len(summary_rows)}/{len(rows)}，整份文本框 {whole}，"
        f"形态不一致 {bad}；报告 {args.json} / {args.report}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
