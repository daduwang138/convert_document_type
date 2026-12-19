"""把 docs/baselines/*.json 汇总成可公开引用的 docs/BENCHMARK.md 精度看板。

标准库实现；`--check` 只校验看板是否与 JSON 一致（可用于 CI）。
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINES = ROOT / "docs" / "baselines"
OUTPUT = ROOT / "docs" / "BENCHMARK.md"
HISTORY = ROOT / "docs" / "benchmark_history.json"


def _load(name: str) -> dict:
    return json.loads((BASELINES / name).read_text(encoding="utf-8"))


def _pct(value: float) -> str:
    return f"{value * 100:.2f}%"


def _layout_rows(title: str, payload: dict, source: str) -> list[str]:
    summary = payload.get("summary", {})
    rows = [
        f"### {title}",
        "",
        f"样本 {summary.get('evaluated', 0)}/{summary.get('samples', 0)} 份可评估。",
        "",
        "| 指标 | 结果 |",
        "|---|---|",
        f"| 行位置分 | {summary.get('mean_line_position', 0):.4f} |",
        f"| 严格对齐率 | {summary.get('mean_line_aligned', 0):.4f} |",
        f"| 文本块 IoU | {summary.get('mean_block_iou', 0):.4f} |",
        f"| 文本块召回 | {summary.get('mean_block_recall', 0):.4f} |",
        f"| 阅读顺序 Kendall τ | {summary.get('mean_reading_order_tau', 0):.4f} |",
        f"| 页匹配率 | {summary.get('mean_page_match_rate', 0):.4f} |",
        "",
        f"数据源：`docs/baselines/{source}`",
        "",
    ]
    return rows


def _formula_rows() -> list[str]:
    samples = _load("formula_retention.json").get("samples", {})
    ok = {
        key: value
        for key, value in samples.items()
        if value.get("status") == "ok" and value.get("formula_lines")
    }
    total = sum(int(value["formula_lines"]) for value in ok.values())
    editable = sum(int(value["editable"]) for value in ok.values())
    evaluable = sum(int(value.get("evaluable_lines", 0)) for value in ok.values())
    evaluable_editable = sum(int(value.get("evaluable_editable", 0)) for value in ok.values())
    math = {key: value for key, value in ok.items() if "arxiv_math_" in key}
    math_total = sum(int(value["formula_lines"]) for value in math.values())
    math_editable = sum(int(value["editable"]) for value in math.values())
    math_evaluable = sum(int(value.get("evaluable_lines", 0)) for value in math.values())
    math_evaluable_editable = sum(
        int(value.get("evaluable_editable", 0)) for value in math.values()
    )
    display_total = sum(int(value.get("display_lines", 0)) for value in ok.values())
    display_editable = sum(int(value.get("display_editable", 0)) for value in ok.values())
    inline_total = sum(int(value.get("inline_lines", 0)) for value in ok.values())
    inline_editable = sum(int(value.get("inline_editable", 0)) for value in ok.values())
    return [
        "## 公式可编辑率",
        "",
        "| 范围 | 公式行（含短片段） | 可评估对象 | 可编辑 | 保守可编辑率 | 可评估可编辑率 |",
        "|---|---:|---:|---:|---:|---:|",
        f"| 全量含公式样本（{len(ok)} 份） | {total} | {evaluable} | {editable} "
        f"| {_pct(editable / total)} | {_pct(evaluable_editable / max(evaluable, 1))} |",
        f"| arXiv 数学/统计论文（{len(math)} 份） | {math_total} | {math_evaluable} "
        f"| {math_editable} | {_pct(math_editable / math_total)} "
        f"| {_pct(math_evaluable_editable / max(math_evaluable, 1))} |",
        "",
        "| 公式类型 | 对象数 | 可编辑 | 可编辑率 |",
        "|---|---:|---:|---:|",
        f"| 独立公式行 | {display_total} | {display_editable} | {_pct(display_editable / max(display_total, 1))} |",
        f"| 混排行内公式 | {inline_total} | {inline_editable} | {_pct(inline_editable / max(inline_total, 1))} |",
        "",
        "“保守可编辑率”沿用历史同分母，正文单个变量等过短片段按未转公式计；"
        "“可评估可编辑率”只统计独立公式行与可复算的行内数学片段（OMML 文本并集覆盖率 ≥0.70）。",
        "",
        "数据源：`docs/baselines/formula_retention.json`",
        "",
    ]


def _table_rows() -> list[str]:
    summary = _load("table_cer.json").get("summary", {})
    rows = [
        "## 扫描件表格（5 份文档 / 10 个表格页）",
        "",
        "| 劣化条件 | 单元格 CER | 单元格 F1 | 结构一致率 | 目标 |",
        "|---|---:|---:|---:|---|",
    ]
    for condition in ("clean-200", "jpeg-50", "rotate-0.7"):
        item = summary.get(condition)
        if not item:
            continue
        rows.append(
            f"| {condition} | {_pct(float(item['cell_cer']))} | {item['cell_f1']:.4f} | "
            f"{_pct(float(item['structure_rate']))}（{round(item['structure_rate'] * item['structure_pages'])}/{item['structure_pages']}） | "
            "CER ≤1%、F1 ≥0.95、结构 100% |"
        )
    rows.extend(
        [
            "",
            "数据源：`docs/baselines/table_cer.json`",
            "",
        ]
    )
    return rows


def snapshot_from_baselines() -> dict:
    """提取可跨版本对比的核心质量指标快照（百分比统一保留 4 位小数）。"""
    flow = _load("layout_iou_flow.json").get("summary", {})
    fixed = _load("layout_iou_fixed.json").get("summary", {})
    samples = _load("formula_retention.json").get("samples", {})
    ok = {
        key: value
        for key, value in samples.items()
        if value.get("status") == "ok" and value.get("formula_lines")
    }
    total = sum(int(value["formula_lines"]) for value in ok.values()) or 1
    editable = sum(int(value["editable"]) for value in ok.values())
    math = {key: value for key, value in ok.items() if "arxiv_math_" in key}
    math_total = sum(int(value["formula_lines"]) for value in math.values()) or 1
    math_editable = sum(int(value["editable"]) for value in math.values())
    table = _load("table_cer.json").get("summary", {}).get("clean-200", {})
    return {
        "flow_line_position": round(float(flow.get("mean_line_position", 0)), 4),
        "flow_line_aligned": round(float(flow.get("mean_line_aligned", 0)), 4),
        "fixed_line_position": round(float(fixed.get("mean_line_position", 0)), 4),
        "fixed_line_aligned": round(float(fixed.get("mean_line_aligned", 0)), 4),
        "formula_editable_rate": round(editable / total, 4),
        "math_formula_editable_rate": round(math_editable / math_total, 4),
        "table_cell_cer_clean": round(float(table.get("cell_cer", 0)), 4),
        "table_cell_f1_clean": round(float(table.get("cell_f1", 0)), 4),
        "table_structure_rate": round(float(table.get("structure_rate", 0)), 4),
    }


def _history_rows(history_path: Path = HISTORY) -> list[str]:
    rows = ["## 版本曲线", ""]
    history = json.loads(history_path.read_text(encoding="utf-8")) if history_path.is_file() else []
    if not history:
        rows.extend(["暂无历史记录。", ""])
        return rows
    rows.extend(
        [
            "| 日期 | 提交 | 流式位置/对齐 | 固定位置/对齐 | 公式可编辑率 | 数学公式 | 表格 F1 | 表格结构 |",
            "|---|---|---|---:|---:|---:|---:|---:|",
        ]
    )
    for item in history:
        rows.append(
            f"| {item.get('recorded_at', '')} | `{item.get('commit', 'unknown')}` | "
            f"{item.get('flow_line_position', 0):.4f} / {item.get('flow_line_aligned', 0):.4f} | "
            f"{item.get('fixed_line_position', 0):.4f} / {item.get('fixed_line_aligned', 0):.4f} | "
            f"{_pct(float(item.get('formula_editable_rate', 0)))} | "
            f"{_pct(float(item.get('math_formula_editable_rate', 0)))} | "
            f"{item.get('table_cell_f1_clean', 0):.4f} | "
            f"{_pct(float(item.get('table_structure_rate', 0)))} |"
        )
    rows.extend(["", "数据源：`docs/benchmark_history.json`（`--record` 追加）", ""])
    return rows


def record_history(
    history_path: Path = HISTORY,
    *,
    recorded_at: str | None = None,
    commit: str | None = None,
) -> dict:
    """追加一条当前基线快照；同 commit + 同指标时不重复追加。"""
    if recorded_at is None:
        recorded_at = date.today().isoformat()
    if commit is None:
        try:
            completed = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            commit = completed.stdout.strip() or "unknown"
        except (OSError, subprocess.TimeoutExpired):
            commit = "unknown"
    history: list[dict] = (
        json.loads(history_path.read_text(encoding="utf-8")) if history_path.is_file() else []
    )
    snapshot = {
        "recorded_at": recorded_at,
        "commit": commit,
        **snapshot_from_baselines(),
    }
    identity = {
        key: value for key, value in snapshot.items() if key not in {"recorded_at", "commit"}
    }
    if history:
        last = history[-1]
        last_identity = {
            key: value for key, value in last.items() if key not in {"recorded_at", "commit"}
        }
        if last.get("commit") == commit and last_identity == identity:
            return last
    history.append(snapshot)
    history_path.write_text(
        json.dumps(history, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return snapshot


def _perf_rows() -> list[str]:
    rows = ["## 性能", ""]
    guard = _load("perf_20261217_page_guard.json")
    rows.extend(
        [
            "### 页数守护后（`perf_20261217_page_guard.json`）",
            "",
            "| 样本 | 页数 | 并发 | 耗时 (s) | 推 100 页 (s) | 达标 |",
            "|---|---:|---:|---:|---:|---|",
        ]
    )
    for item in guard.get("rows", []):
        rows.append(
            f"| {item['sample']} | {item['pages']} | {item['workers']} | {item['seconds']:.2f} | "
            f"{item['projected_100_pages']:.2f} | {'是' if item.get('within_target') else '否'} |"
        )
    fastpath = _load("perf_20261217_fixed_layout_fastpath.json")
    rows.extend(
        [
            "",
            "### 固定版式快速路径（`perf_20261217_fixed_layout_fastpath.json`）",
            "",
            "| 样本 | 页数 | 耗时 (s) | 推 100 页 (s) |",
            "|---|---:|---:|---:|",
        ]
    )
    for item in fastpath.get("rows", []):
        rows.append(
            f"| {item['sample']} | {item['pages']} | {item['seconds']:.2f} | "
            f"{item['projected_100_pages']:.2f} |"
        )
    big = _load("911pages.json")
    rows.extend(
        [
            "",
            "### 长文档（`911pages.json`）",
            "",
            f"- 911 页固定版式：**{big.get('minutes', 0):.2f} 分钟**，产物 **{big.get('docx_mb', 0):.1f} MB**，"
            f"字符召回 **{big.get('char_recall', 0):.4f}**。",
            "",
            "数据源：`docs/baselines/perf_20261217_page_guard.json`、"
            "`perf_20261217_fixed_layout_fastpath.json`、`911pages.json`",
            "",
        ]
    )
    return rows


def build_markdown(history_path: Path = HISTORY) -> str:
    """根据基线 JSON 与历史快照生成稳定的 Markdown 看板文本。"""
    lines = [
        "# 公开精度看板",
        "",
        "> 本文件由 `tools/build_benchmark_dashboard.py` 从 `docs/baselines/*.json` 生成，请勿手改。",
        "> 更新基线后运行 `py -3.12 -m tools.build_benchmark_dashboard` 刷新；",
        "> CI 通过 `py -3.12 -m tools.build_benchmark_dashboard --check` 校验数字与 JSON 一致。",
        "> 提交前门禁 `py -3.12 -m tools.benchmark_gate --check` 同时校验核心指标阈值、公开语料清单（111 份，PDF 下载到 gitignore 的 `tests/公开样本/`）与本看板同步。",
        "",
        "## 版式保真（PDF→Word）",
        "",
    ]
    lines.extend(
        _layout_rows(
            "可编辑流式（页数守护后）", _load("layout_iou_flow.json"), "layout_iou_flow.json"
        )
    )
    lines.extend(
        _layout_rows(
            "定位式固定版式",
            _load("layout_iou_fixed.json"),
            "layout_iou_fixed.json",
        )
    )
    lines.extend(_formula_rows())
    lines.extend(_table_rows())
    lines.extend(_history_rows(history_path))
    lines.extend(_perf_rows())
    return "\n".join(lines).rstrip() + "\n"


def _normalize(text: str) -> str:
    return text.replace("\r\n", "\n")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="只检查看板是否与基线 JSON 一致")
    parser.add_argument("--record", action="store_true", help="追加当前核心指标到版本历史")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--history", type=Path, default=HISTORY)
    args = parser.parse_args(argv)
    if args.record:
        recorded = record_history(args.history)
        print(f"已记录版本快照 {recorded['recorded_at']} {recorded['commit']}")
    generated = build_markdown(args.history)
    if args.check:
        current = args.output.read_text(encoding="utf-8") if args.output.is_file() else ""
        if _normalize(current) != generated:
            print(
                f"看板已过期，请运行 python -m tools.build_benchmark_dashboard 刷新 {args.output}"
            )
            return 1
        print(f"BENCHMARK OK {args.output}")
        return 0
    args.output.write_text(generated, encoding="utf-8")
    print(f"已生成 {args.output}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
