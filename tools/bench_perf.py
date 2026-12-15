"""PDF→Word 端到端性能基线：按「页/秒」折算到 100 页，用于回归指标 7。

为什么单独做这个工具：`docs/INDUSTRY_LEADER_GAP.md` 的指标 7 写「100 页文本层
PDF→Word ≤ 30 s」，但此前只有一个「911 页 830 s」的折算值，既没有复现命令，
也没有把分块并行后的真实收益记下来。这里把「同一批样本、不同并发数」的实测
固化成 JSON + Markdown，任何人一条命令就能重跑。

    py -3.12 -m tools.bench_perf                          # 默认 4 份公开样本 + 两份切片
    py -3.12 -m tools.bench_perf --workers 1,3,6 --repeat 2
    py -3.12 -m tools.bench_perf --output docs/baselines/perf.json --markdown docs/baselines/perf.md

口径说明：
- 只统计**转换本体**（子进程里的版面分析 + 落版 + 合并），不含 Python 解释器启动与
  CLI 参数解析，因此比 `py -3.12 -m convert_tool.cli` 的墙钟时间略短（实测差约 1–2 s）。
- 「100 页折算」= 秒/页 × 100，用于和指标 7 的目标线对齐；样本不足 100 页时是外推值，
  报告里显式标注 `projected=True`。
"""

from __future__ import annotations

import argparse
import json
import os
import tempfile
import time
from pathlib import Path

from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.factory import build_converter_registry

SAMPLE_DIR = Path("tests/测试文件")
TARGET_SECONDS_100_PAGES = 30.0

# 默认样本：文本层、页数 50–80、内容形态各异（白皮书图表页 / 报告 / 论文双栏）
DEFAULT_SAMPLES: list[tuple[str, int | None]] = [
    ("公开-云计算白皮书2024.pdf", None),
    ("公开-可信数据空间发展报告.pdf", None),
    ("公开-数字中国发展报告2024.pdf", None),
    ("公开-arxiv_cs_lg_02.pdf", None),
]

# 切片样本：仓库里最接近「100 页」的现实文档，切出前 N 页按整份口径计时
DEFAULT_SLICES: list[tuple[str, int]] = [
    ("AI系统：原理与架构--911页.pdf", 100),
    ("公开-病历基础模板_黑龙江.pdf", 77),
]


def page_count(path: Path) -> int:
    import pymupdf

    document = pymupdf.open(str(path))
    try:
        return document.page_count
    finally:
        document.close()


def slice_pdf(source: Path, pages: int, target: Path) -> Path:
    """取前 pages 页另存，用于「100 页」口径的整份计时。"""
    import pymupdf

    document = pymupdf.open(str(source))
    try:
        sliced = pymupdf.open()
        sliced.insert_pdf(document, from_page=0, to_page=min(pages, document.page_count) - 1)
        sliced.save(str(target))
        sliced.close()
    finally:
        document.close()
    return target


def convert_once(source: Path, output: Path) -> float:
    """跑一次 PDF→DOCX，返回耗时秒数（输出文件先删掉，避免命中缓存）。"""
    output.unlink(missing_ok=True)
    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    context = ConversionContext(key, source, output)
    started = time.perf_counter()
    build_converter_registry().resolve(key).convert(context)
    return time.perf_counter() - started


def run_suite(
    samples: list[tuple[str, int | None]],
    slices: list[tuple[str, int]],
    directory: Path,
    workers: list[int],
    repeat: int,
) -> dict:
    rows: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="bench-perf-") as folder:
        workspace = Path(folder)
        prepared: list[tuple[str, Path, int, bool]] = []
        for name, _limit in samples:
            path = directory / name
            if not path.exists():
                print(f"跳过（缺失）：{name}", flush=True)
                continue
            prepared.append((name, path, page_count(path), False))
        for name, pages in slices:
            path = directory / name
            if not path.exists():
                print(f"跳过（缺失）：{name}", flush=True)
                continue
            target = slice_pdf(path, pages, workspace / f"slice_{path.stem[:12]}.pdf")
            prepared.append((f"{name}（前 {pages} 页）", target, page_count(target), True))

        for label, path, pages, is_slice in prepared:
            for worker in workers:
                os.environ["CONVERT_CHUNK_WORKERS"] = str(worker)
                best = min(
                    convert_once(path, workspace / f"out_{pages}_{worker}.docx")
                    for _ in range(max(1, repeat))
                )
                per_page = best / pages if pages else 0.0
                row = {
                    "sample": label,
                    "pages": pages,
                    "workers": worker,
                    "seconds": round(best, 2),
                    "seconds_per_page": round(per_page, 4),
                    "projected_100_pages": round(per_page * 100, 2),
                    "projected": pages < 100,
                    "within_target": per_page * 100 <= TARGET_SECONDS_100_PAGES,
                    "slice": is_slice,
                }
                rows.append(row)
                print(
                    f"{label[:34]:<36} {pages:>4} 页 workers={worker} "
                    f"{best:6.2f}s  {per_page:.3f} s/页  100 页折算 {per_page * 100:5.1f}s",
                    flush=True,
                )
    return {
        "generated_at": time.strftime("%Y-%m-%d %H:%M"),
        "target_seconds_100_pages": TARGET_SECONDS_100_PAGES,
        "rows": rows,
    }


def summarize(payload: dict) -> str:
    rows = payload["rows"]
    lines = [
        f"生成时间：{payload['generated_at']}　目标线：100 页 ≤ "
        f"{payload['target_seconds_100_pages']:.0f} s",
        "",
        "| 样本 | 页 | 并发 | 耗时 | 秒/页 | 100 页折算 | 达标 |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        projected = "（外推）" if row["projected"] else ""
        lines.append(
            f"| {row['sample']} | {row['pages']} | {row['workers']} | {row['seconds']}s | "
            f"{row['seconds_per_page']} | {row['projected_100_pages']}s{projected} | "
            f"{'✅' if row['within_target'] else '❌'} |"
        )
    by_worker: dict[int, list[dict]] = {}
    for row in rows:
        by_worker.setdefault(row["workers"], []).append(row)
    lines += [
        "",
        "| 并发 | 样本数 | 平均 100 页折算 | 最慢 100 页折算 | 全部达标 |",
        "|---|---|---|---|---|",
    ]
    for worker in sorted(by_worker):
        members = by_worker[worker]
        values = [row["projected_100_pages"] for row in members]
        lines.append(
            f"| {worker} | {len(members)} | {sum(values) / len(values):.1f}s | "
            f"{max(values):.1f}s | {'是' if all(row['within_target'] for row in members) else '否'} |"
        )
    serial = [row for row in rows if row["workers"] == 1]
    parallel = [row for row in rows if row["workers"] > 1]
    if serial and parallel:
        serial_time = sum(row["seconds"] for row in serial)
        best_by_sample: dict[str, float] = {}
        for row in parallel:
            current = best_by_sample.get(row["sample"])
            if current is None or row["seconds"] < current:
                best_by_sample[row["sample"]] = row["seconds"]
        parallel_time = sum(best_by_sample.values())
        if parallel_time > 0:
            lines += [
                "",
                f"并行相对单进程提速：**{serial_time / parallel_time:.2f}×**（同批样本总耗时）",
            ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=SAMPLE_DIR)
    parser.add_argument("--workers", default="1,3,6", help="逗号分隔的并发数，默认 1,3,6")
    parser.add_argument("--repeat", type=int, default=1, help="每档并发重复次数，取最快")
    parser.add_argument("--only", default=None, help="只跑文件名包含该子串的样本")
    parser.add_argument("--no-slices", action="store_true", help="跳过 100 页切片样本")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--markdown", type=Path)
    args = parser.parse_args()

    samples = DEFAULT_SAMPLES
    if args.only:
        samples = [row for row in samples if args.only in row[0]]
    slices = [] if args.no_slices else DEFAULT_SLICES
    workers = [int(item) for item in args.workers.split(",") if item.strip()]
    payload = run_suite(samples, slices, args.dir, workers, args.repeat)
    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(f"\n已写入 {args.output}")
    table = summarize(payload)
    print("\n" + table)
    if args.markdown is not None:
        args.markdown.parent.mkdir(parents=True, exist_ok=True)
        args.markdown.write_text(table + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
