"""公开基准提交门禁：清单完整性、看板同步与核心指标阈值一次校验。

默认检查可在 pre-commit / CI 运行（不依赖本地大文件）：
    py -3.12 -m tools.benchmark_gate --check

本地补完公开样本后可追加核验文件存在与 sha256：
    py -3.12 -m tools.benchmark_gate --check --require-samples
"""

from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "tools" / "public_corpus.json"
SAMPLES = ROOT / "tests" / "公开样本"
BASELINES = ROOT / "docs" / "baselines"
STRUCTURE_BASELINE = BASELINES / "docx_structure.json"
DASHBOARD = ROOT / "docs" / "BENCHMARK.md"
MIN_PUBLIC_DOCUMENTS = 100
ALLOWED_CATEGORIES = {
    "academic_oa",
    "gov_report",
    "gov_bulletin",
    "gov_business",
    "industry_whitepaper",
    "research_report",
    "policy_paper",
    "medical_record",
    "medical_prescription",
    "id_specimen",
}


@dataclass(frozen=True)
class Rule:
    label: str
    actual: float
    expected: str
    ok: bool


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _ratio(numerator: int | float, denominator: int | float) -> float:
    return float(numerator) / max(float(denominator), 1.0)


def _formula_metrics() -> tuple[float, float, float, float]:
    samples = _load(BASELINES / "formula_retention.json").get("samples", {})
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
    return (
        _ratio(editable, total),
        _ratio(evaluable_editable, evaluable),
        _ratio(math_editable, math_total),
        _ratio(math_evaluable_editable, math_evaluable),
    )


def _rules() -> list[Rule]:
    flow = _load(BASELINES / "layout_iou_flow.json").get("summary", {})
    fixed = _load(BASELINES / "layout_iou_fixed.json").get("summary", {})
    table = _load(BASELINES / "table_cer.json").get("summary", {}).get("clean-200", {})
    formula, formula_eval, math_formula, math_eval = _formula_metrics()
    rules = [
        Rule(
            "流式行位置分",
            float(flow.get("mean_line_position", 0)),
            ">= 0.95",
            float(flow.get("mean_line_position", 0)) >= 0.95,
        ),
        Rule(
            "流式严格对齐",
            float(flow.get("mean_line_aligned", 0)),
            ">= 0.88",
            float(flow.get("mean_line_aligned", 0)) >= 0.88,
        ),
        Rule(
            "流式页匹配",
            float(flow.get("mean_page_match_rate", 0)),
            ">= 0.95",
            float(flow.get("mean_page_match_rate", 0)) >= 0.95,
        ),
        Rule(
            "固定行位置分",
            float(fixed.get("mean_line_position", 0)),
            ">= 0.95",
            float(fixed.get("mean_line_position", 0)) >= 0.95,
        ),
        Rule(
            "固定严格对齐",
            float(fixed.get("mean_line_aligned", 0)),
            ">= 0.88",
            float(fixed.get("mean_line_aligned", 0)) >= 0.88,
        ),
        Rule(
            "固定页匹配",
            float(fixed.get("mean_page_match_rate", 0)),
            ">= 0.95",
            float(fixed.get("mean_page_match_rate", 0)) >= 0.95,
        ),
        Rule("公式保守可编辑", formula, ">= 0.88", formula >= 0.88),
        Rule("公式可评估", formula_eval, ">= 0.95", formula_eval >= 0.95),
        Rule("数学公式保守", math_formula, ">= 0.90", math_formula >= 0.90),
        Rule("数学公式可评估", math_eval, ">= 0.95", math_eval >= 0.95),
        Rule(
            "表格单元格 CER",
            float(table.get("cell_cer", 1)),
            "<= 0.01",
            float(table.get("cell_cer", 1)) <= 0.01,
        ),
        Rule(
            "表格单元格 F1",
            float(table.get("cell_f1", 0)),
            ">= 0.95",
            float(table.get("cell_f1", 0)) >= 0.95,
        ),
        Rule(
            "表格结构一致率",
            float(table.get("structure_rate", 0)),
            ">= 0.88",
            float(table.get("structure_rate", 0)) >= 0.88,
        ),
    ]
    return rules


def _corpus_errors() -> list[str]:
    errors: list[str] = []
    if not MANIFEST.is_file():
        return [f"缺少公开语料清单：{MANIFEST}"]
    payload = _load(MANIFEST)
    documents = payload.get("documents", [])
    if len(documents) < MIN_PUBLIC_DOCUMENTS:
        errors.append(f"公开语料仅 {len(documents)} 份，少于 {MIN_PUBLIC_DOCUMENTS} 份")
    names: set[str] = set()
    urls: set[str] = set()
    for index, item in enumerate(documents, start=1):
        label = f"清单第 {index} 条"
        for field in ("name", "url", "category", "source", "license"):
            if not str(item.get(field, "")).strip():
                errors.append(f"{label} 缺少字段 {field}")
        name = str(item.get("name", ""))
        url = str(item.get("url", ""))
        if not name.endswith(".pdf"):
            errors.append(f"{label} 文件名不是 .pdf：{name}")
        if name in names:
            errors.append(f"{label} 文件名重复：{name}")
        names.add(name)
        if not url.startswith("arxiv:"):
            if url in urls:
                errors.append(f"{label} URL 重复：{url}")
            urls.add(url)
        category = str(item.get("category", ""))
        if category not in ALLOWED_CATEGORIES:
            errors.append(f"{label} 未知类别：{category}")
        if not url.startswith(("http://", "https://", "arxiv:")):
            errors.append(f"{label} URL 协议不受支持：{url}")
        if str(item.get("source", "")).startswith("arXiv"):
            if not str(item.get("arxiv_id", "")).strip():
                errors.append(f"{label} 缺少 arxiv_id，下载结果不可复现")
            if not str(item.get("title", "")).strip():
                errors.append(f"{label} 缺少 arXiv 标题")
    return errors


def _sample_errors() -> list[str]:
    manifest = SAMPLES / "manifest.local.json"
    if not manifest.is_file():
        return [f"缺少本地样本清单：{manifest}"]
    payload = _load(manifest)
    errors: list[str] = []
    rows = payload.get("documents", [])
    if len(rows) < MIN_PUBLIC_DOCUMENTS:
        errors.append(f"本地样本仅 {len(rows)} 条，少于 {MIN_PUBLIC_DOCUMENTS} 条")
    failed = payload.get("failed") or []
    if failed:
        errors.append(f"本地样本下载失败：{', '.join(str(name) for name in failed[:8])}")
    for row in rows:
        path = SAMPLES / str(row.get("name", ""))
        if not path.is_file():
            errors.append(f"缺少样本文件：{path.name}")
            continue
        expected = str(row.get("sha256", ""))
        if expected and _sha256(path) != expected:
            errors.append(f"样本 sha256 不一致：{path.name}")
    return errors


def _structure_summary() -> dict:
    """Word 产物结构基线；只记录数值，阈值等指标口径确定后再设置。"""
    if not STRUCTURE_BASELINE.is_file():
        return {}
    return _load(STRUCTURE_BASELINE).get("summary", {})


def _dashboard_errors() -> list[str]:
    from tools.build_benchmark_dashboard import build_markdown

    if not DASHBOARD.is_file():
        return [f"缺少看板文件：{DASHBOARD}"]
    current = DASHBOARD.read_text(encoding="utf-8").replace("\r\n", "\n")
    if current != build_markdown():
        return [
            "docs/BENCHMARK.md 与 docs/baselines/*.json 不一致，请运行 build_benchmark_dashboard"
        ]
    return []


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="运行基准门禁（默认）")
    parser.add_argument(
        "--require-samples", action="store_true", help="额外核验 tests/公开样本 文件存在与 sha256"
    )
    args = parser.parse_args(argv)

    errors = _corpus_errors() + _dashboard_errors()
    if args.require_samples:
        errors.extend(_sample_errors())
    rules = _rules()
    failed_rules = [rule for rule in rules if not rule.ok]

    print(
        f"公开语料：{len(_load(MANIFEST).get('documents', []))} 份（要求 >= {MIN_PUBLIC_DOCUMENTS}）"
    )
    for rule in rules:
        mark = "PASS" if rule.ok else "FAIL"
        print(f"[{mark}] {rule.label}: {rule.actual:.4f}（要求 {rule.expected}）")
    structure = _structure_summary()
    if structure:
        print(
            f"[INFO] 整份可重排的文档占比: {structure.get('editable_document_rate', 0):.4f}"
            "（暂未设阈值）"
        )
        print(
            f"[INFO] 平均可编辑块占比: {structure.get('mean_editable_ratio', 0):.4f}（暂未设阈值）"
        )
    if args.require_samples:
        manifest = _load(SAMPLES / "manifest.local.json")
        print(f"本地公开样本：{manifest.get('ok', 0)}/{manifest.get('count', 0)} 份可用")
    if errors:
        print("\n门禁失败：")
        for error in errors:
            print(f"- {error}")
    if failed_rules:
        print("\n指标未达标：")
        for rule in failed_rules:
            print(f"- {rule.label}: {rule.actual:.4f}（要求 {rule.expected}）")
    if errors or failed_rules:
        return 1
    print("\n基准门禁通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
