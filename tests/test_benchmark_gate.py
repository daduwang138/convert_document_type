from __future__ import annotations

import json

from tools import benchmark_gate


def test_public_corpus_manifest_has_at_least_100_unique_documents() -> None:
    payload = json.loads(benchmark_gate.MANIFEST.read_text(encoding="utf-8"))
    documents = payload["documents"]
    assert len(documents) >= benchmark_gate.MIN_PUBLIC_DOCUMENTS
    names = [item["name"] for item in documents]
    assert len(names) == len(set(names))
    static_urls = [item["url"] for item in documents if not item["url"].startswith("arxiv:")]
    assert len(static_urls) == len(set(static_urls))
    assert {item["category"] for item in documents} <= benchmark_gate.ALLOWED_CATEGORIES


def test_benchmark_gate_passes_on_current_baselines() -> None:
    assert benchmark_gate.main(["--check"]) == 0


def test_benchmark_gate_reports_structure_without_threshold(capsys, monkeypatch, tmp_path) -> None:
    """产物结构指标只报告数值；数值很低也不能让门禁失败，阈值尚未确定。"""
    baseline = tmp_path / "docx_structure.json"
    baseline.write_text(
        json.dumps({"summary": {"editable_document_rate": 0.1, "mean_editable_ratio": 0.2}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(benchmark_gate, "STRUCTURE_BASELINE", baseline)

    assert benchmark_gate._structure_summary()["editable_document_rate"] == 0.1
    assert benchmark_gate.main(["--check"]) == 0
    output = capsys.readouterr().out
    assert "[INFO] 整份可重排的文档占比: 0.1000（暂未设阈值）" in output
    assert "[INFO] 平均可编辑块占比: 0.2000（暂未设阈值）" in output


def test_benchmark_gate_ignores_missing_structure_baseline(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(benchmark_gate, "STRUCTURE_BASELINE", tmp_path / "missing.json")
    assert benchmark_gate._structure_summary() == {}


def test_benchmark_gate_rejects_small_corpus(monkeypatch, tmp_path) -> None:
    small = tmp_path / "public_corpus.json"
    small.write_text(
        json.dumps(
            {
                "documents": [
                    {
                        "name": "only.pdf",
                        "url": "https://example.com/only.pdf",
                        "category": "gov_report",
                        "source": "test",
                        "license": "test",
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(benchmark_gate, "MANIFEST", small)
    errors = benchmark_gate._corpus_errors()
    assert any("少于 100 份" in error for error in errors)


def test_benchmark_gate_rejects_duplicate_names(monkeypatch, tmp_path) -> None:
    row = {
        "name": "dup.pdf",
        "url": "https://example.com/a.pdf",
        "category": "gov_report",
        "source": "test",
        "license": "test",
    }
    duplicated = tmp_path / "public_corpus.json"
    duplicated.write_text(
        json.dumps({"documents": [row, {**row, "url": "https://example.com/b.pdf"}]}),
        encoding="utf-8",
    )
    monkeypatch.setattr(benchmark_gate, "MANIFEST", duplicated)
    errors = benchmark_gate._corpus_errors()
    assert any("文件名重复" in error for error in errors)
