"""P1-07 结构评测工具（tools/structure_sources.py + tools/eval_structure.py）的单元测试。

覆盖：均匀抽样、三方适配器（Acrobat docx / MinerU markdown / Docling payload）、来源条目→行池匹配、
行级投票与 `score_clip` 计分、阈值派生/门禁比较与基线读写。
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from tools import eval_structure
from tools.eval_structure import build_clip_stream, match_source_lines
from tools.structure_sources import (
    ROLE_BODY,
    ROLE_HEADING,
    ROLE_LIST,
    SourceItem,
    docling_role,
    docling_source_payload,
    parse_acrobat_docx,
    parse_mineru_markdown,
)


def test_sample_pages_even_with_endpoints() -> None:
    assert eval_structure.sample_pages(61, 8) == [0, 9, 17, 26, 34, 43, 51, 60]
    assert eval_structure.sample_pages(5, 8) == [0, 1, 2, 3, 4]
    assert eval_structure.sample_pages(1, 8) == [0]
    assert eval_structure.sample_pages(0, 8) == []


def test_parse_acrobat_docx_roles_and_cells(tmp_path: Any) -> None:
    import docx
    from docx.oxml import OxmlElement

    document = docx.Document()
    document.add_paragraph("第一章 概述", style="Heading 1")
    document.add_paragraph("1.1 背景", style="Heading 2")
    list_paragraph = document.add_paragraph("列表项一")
    paragraph_properties = list_paragraph._p.get_or_add_pPr()
    num_properties = OxmlElement("w:numPr")
    paragraph_properties.append(num_properties)
    document.add_paragraph("这是一段普通正文。")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "指标"
    table.cell(0, 1).text = "单位"
    table.cell(1, 0).text = "42"
    table.cell(1, 1).text = "万吨"
    path = tmp_path / "acrobat.docx"
    document.save(str(path))

    doc = parse_acrobat_docx(path)
    roles = [(item.role, item.level, item.text) for item in doc.items]
    assert (ROLE_HEADING, 1, "第一章概述") in roles
    assert (ROLE_HEADING, 2, "1.1背景") in roles
    assert (ROLE_LIST, 0, "列表项一") in roles
    assert (ROLE_BODY, 0, "这是一段普通正文。") in roles
    # 表格单元格只收有信息的（“42”是纯数字被过滤）
    assert doc.table_cells == ["指标", "单位", "万吨"]


def test_parse_mineru_markdown_structure() -> None:
    markdown = "\n".join(
        [
            "<!-- page 1 of 2 -->",
            "",
            "# 中华人民共和国统计公报",
            "",
            "## （上接1版）",
            "",
            "全年粮食产量71488万吨，比上年增加<sup>[21]</sup>。",
            "",
            "- 列表一",
            "- 列表二",
            "",
            "1. 编号项",
            "",
            "![Image block](doc:abc/page:1/block:1)",
            "",
            "image content",
            "",
            '<small><span class="docvortex-page-footnote">1 注释文本</span></small>',
            "",
            "| 产品名称 | 产量 |",
            "| --- | --- |",
            "| 钢材<sup>[23]</sup> | 144612.1 |",
            "| 3 | 4 |",
            "",
            "<!-- page 2 of 2 -->",
            "",
            "第二页正文段落。",
        ]
    )
    doc = parse_mineru_markdown(markdown)
    headings = [(item.level, item.text) for item in doc.items if item.role == ROLE_HEADING]
    assert headings == [(1, "中华人民共和国统计公报"), (2, "(上接1版)")]
    lists = [item.text for item in doc.items if item.role == ROLE_LIST]
    assert lists == ["列表一", "列表二", "编号项"]
    bodies = [item.text for item in doc.items if item.role == ROLE_BODY]
    assert any("全年粮食产量71488万吨" in text and "[21]" in text for text in bodies)
    assert "imagecontent" not in [text.lower() for text in bodies]
    assert any("第二页正文段落" in text for text in bodies)
    assert all("注释" not in text for text in bodies)
    assert doc.table_cells == ["产品名称", "产量", "钢材[23]", "144612.1"]


def test_docling_role_mapping_and_payload() -> None:
    assert docling_role("section_header", 2) == (ROLE_HEADING, 2)
    assert docling_role("title", 0) == (ROLE_HEADING, 1)
    assert docling_role("list_item", 0) == (ROLE_LIST, 0)
    assert docling_role("text", 0) == (ROLE_BODY, 0)
    assert docling_role("caption", 0) is None
    assert docling_role("table", 0) is None

    def label(name: str) -> Any:
        return SimpleNamespace(name=name)

    items = [
        (SimpleNamespace(label=label("section_header"), text="1 引言"), 1),
        (SimpleNamespace(label=label("text"), text="正文第一段"), 0),
        (SimpleNamespace(label=label("list_item"), text="要点一"), 0),
        (SimpleNamespace(label=label("caption"), text="图1 示意"), 0),
        (
            SimpleNamespace(
                label=label("table"),
                data=SimpleNamespace(
                    table_cells=[
                        SimpleNamespace(text="指标"),
                        SimpleNamespace(text="42"),
                        SimpleNamespace(text="亿元"),
                    ]
                ),
            ),
            0,
        ),
    ]
    document = SimpleNamespace(iterate_items=lambda: iter(items))
    payload = docling_source_payload(document)
    assert payload["items"] == [
        {"role": ROLE_HEADING, "level": 1, "text": "1引言"},
        {"role": ROLE_BODY, "level": 0, "text": "正文第一段"},
        {"role": ROLE_LIST, "level": 0, "text": "要点一"},
    ]
    assert payload["table_cells"] == ["指标", "亿元"]


def _line(text: str, role: str = ROLE_BODY, level: int = 0) -> SourceItem:
    return SourceItem(role=role, text=text, level=level)


def test_match_source_lines_maps_items_to_pool_lines() -> None:
    page_texts = [
        ["第一行正文内容", "第二行正文内容", "第三行正文内容"],
        ["第二页第一行", "第二页第二行"],
    ]
    stream, spans, pos_line = build_clip_stream(page_texts)
    items = [
        _line("第一行正文内容第二行正文内容"),
        _line("第三行正文内容", role=ROLE_HEADING, level=2),
        _line("第二页第一行第二页第二行"),
    ]
    slots = match_source_lines(items, stream, spans, pos_line)
    assert slots == [0, 0, 1, 2, 2]

    # 只覆盖两条行、另一行无人提及 → 未覆盖行 -1
    partial_items = [_line("第一行正文内容"), _line("第三行正文内容")]
    partial = match_source_lines(partial_items, stream, spans, pos_line)
    assert partial[0] == 0
    assert partial[1] == -1
    assert partial[2] == 1
    assert partial[3] == -1


def _sample_gt_entry() -> dict[str, Any]:
    return {
        "id": "local/样例",
        "group": "local",
        "pdf": "tests/样例.pdf",
        "pages_original": [0],
        "sources": ["acrobat", "docling", "mineru"],
        "pages": [
            {
                "page": 0,
                "original_page": 0,
                "lines": ["一、总则", "第一条内容", "（一）要点", "第二条内容"],
                "regions": [0, 0, 1, 1],
                "roles": ["heading", "body", "list", "body"],
                "levels": [1, 0, 0, 0],
                "para_valid": [0, 1, 2],
                "para_break": [0],
                "order_valid": [[0, 3], [1, 2]],
                "order_discordant": [],
            }
        ],
        "table_cells": ["指标", "万元"],
    }


def _sample_pred(
    roles: list[str] | None = None,
    levels: list[int] | None = None,
    breaks: list[int] | None = None,
    cells: list[str] | None = None,
) -> dict[str, Any]:
    return {
        "pages": [
            {
                "lines": ["一、总则", "第一条内容", "（一）要点", "第二条内容"],
                "regions": [0, 0, 1, 1],
                "roles": roles or ["heading", "body", "list", "body"],
                "levels": levels or [1, 0, 0, 0],
                "breaks": breaks if breaks is not None else [0],
                "table_cells": cells if cells is not None else ["指标", "万元"],
            }
        ]
    }


def test_score_clip_perfect_prediction() -> None:
    result = eval_structure.score_clip(_sample_gt_entry(), _sample_pred())
    assert result["confusion"] == {
        "heading>heading": 1,
        "body>body": 2,
        "list>list": 1,
    }
    assert result["level_denom"] == 1 and result["level_hit"] == 1
    assert result["heading_hit"] == 1 and result["level_hit_on_hit"] == 1
    assert (result["para_tp"], result["para_fp"], result["para_fn"]) == (1, 0, 0)
    assert result["para_valid_total"] == 3
    assert (result["order_valid"], result["order_conc"]) == (2, 2)
    assert result["cell_tp"] == 2 and result["cell_gt"] == 2 and result["cell_pred"] == 2
    assert result["cov_gt_lines"] == 4 and result["cov_aligned"] == 4


def test_score_clip_counts_errors_and_order_conflicts() -> None:
    gt = _sample_gt_entry()
    gt["pages"][0]["order_discordant"] = [[1, 2]]  # 来源一致认为第 3 行（列表）在第 2 行之前
    pred = _sample_pred(
        roles=["body", "body", "body", "body"],  # 漏掉标题与列表
        levels=[0, 0, 0, 0],
        breaks=[],  # 段落全不切
        cells=["指标", "无关格"],
    )
    result = eval_structure.score_clip(gt, pred)
    # 标题：GT heading 1 行，预测为 body → FN；无 FP
    assert result["confusion"]["heading>body"] == 1
    assert result["confusion"]["list>body"] == 1
    assert result["heading_hit"] == 0 and result["level_hit_on_hit"] == 0
    # 段落：GT 有 1 个断点，预测 0 → FN 1；valid=3
    assert (result["para_tp"], result["para_fp"], result["para_fn"]) == (0, 0, 1)
    # 顺序：pair [0,3] 与 [1,2]；[1,2] 的 GT 方向为 "ba"（列表在前），当前顺序 ca<cb → 判 discordant
    assert (result["order_valid"], result["order_conc"]) == (2, 1)
    # 表格：GT 2 格，预测 2 格仅 1 格命中
    assert result["cell_gt"] == 2 and result["cell_pred"] == 2 and result["cell_tp"] == 1


def test_aggregate_and_threshold_roundtrip(tmp_path: Any) -> None:
    gt_entry = _sample_gt_entry()
    result = eval_structure.score_clip(gt_entry, _sample_pred())
    result["key"] = gt_entry["id"]
    result["group"] = "local"
    result["error"] = ""
    aggregated = eval_structure.aggregate_clip_results([result])
    overall = aggregated["overall"]
    assert overall["coverage"]["clips"] == 1
    assert overall["coverage"]["gt_pages"] == 1
    assert overall["coverage"]["line_alignment_rate"] == 1.0
    assert overall["heading"]["f1"] == 1.0
    assert overall["list"]["f1"] == 1.0
    assert overall["paragraph"]["f1"] == 1.0
    assert overall["reading_order"]["kendall_tau"] == 1.0
    assert overall["table_cell"]["f1"] == 1.0
    assert aggregated["local"]["heading"]["f1"] == 1.0
    assert aggregated["public"]["coverage"]["clips"] == 0
    assert aggregated["errors"] == []

    thresholds = eval_structure.derive_thresholds(overall)
    assert thresholds["heading_f1"] == 0.998
    assert thresholds["min_gt_files"] == 1
    assert thresholds["min_gt_pages"] == 1
    assert eval_structure.failed_rules(overall, thresholds) == []

    worse = json.loads(json.dumps(overall))
    worse["heading"]["f1"] = 0.5
    failed = eval_structure.failed_rules(worse, thresholds)
    assert any(key == "heading_f1" for key, _actual, _required in failed)


def test_write_baseline_and_check_baseline(tmp_path: Any) -> None:
    gt_entry = _sample_gt_entry()
    result = eval_structure.score_clip(gt_entry, _sample_pred())
    result["key"] = gt_entry["id"]
    result["group"] = "local"
    result["error"] = ""
    aggregated = eval_structure.aggregate_clip_results([result])
    aggregated["overall"]["editable"] = {
        "mean_editable_ratio": 0.5,
        "editable_document_rate": 0.25,
        "documents": 1,
        "source": "test",
    }
    gt_path = tmp_path / "gt.json"
    gt_path.write_text(
        json.dumps({"schema": eval_structure.SCHEMA_GT, "clips": [gt_entry]}, ensure_ascii=False),
        encoding="utf-8",
    )
    eval_payload = {"generated": "2026-12-30", "metrics": {"overall": aggregated["overall"]}}
    baseline_path = tmp_path / "baseline.json"
    baseline = eval_structure.write_baseline(eval_payload, gt_path, baseline_path)
    assert baseline["schema"] == eval_structure.SCHEMA_BASELINE
    assert baseline["metrics"]["heading"]["f1"] == 1.0

    code, problems = eval_structure.check_baseline(
        baseline_path, gt_path, evaluator=lambda _data: aggregated, verbose=False
    )
    assert code == 0 and problems == []

    # 指标回退 → 拦截
    regressed = json.loads(json.dumps(aggregated))
    regressed["overall"]["paragraph"]["f1"] = 0.5
    code, problems = eval_structure.check_baseline(
        baseline_path, gt_path, evaluator=lambda _data: regressed, verbose=False
    )
    assert code == 1
    assert any("paragraph_f1" in problem for problem in problems)

    # 评测抛错的切片 → 拦截
    broken = json.loads(json.dumps(aggregated))
    broken["errors"] = [{"key": "local/样例", "error": "boom"}]
    code, problems = eval_structure.check_baseline(
        baseline_path, gt_path, evaluator=lambda _data: broken, verbose=False
    )
    assert code == 1
    assert any("评测失败" in problem for problem in problems)

    # GT 变化而基线未更新 → 拦截
    gt_path.write_text(
        json.dumps(
            {"schema": eval_structure.SCHEMA_GT, "clips": [gt_entry, gt_entry]},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    code, problems = eval_structure.check_baseline(
        baseline_path, gt_path, evaluator=lambda _data: aggregated, verbose=False
    )
    assert code == 1
    assert any("伪真值已变化" in problem for problem in problems)


def test_check_baseline_reports_missing_files(tmp_path: Any) -> None:
    code, problems = eval_structure.check_baseline(
        tmp_path / "missing_baseline.json",
        tmp_path / "missing_gt.json",
        evaluator=lambda _data: pytest.fail("不应调用评估"),
        verbose=False,
    )
    assert code == 1
    assert len(problems) == 2


def test_redact_numbers_symmetric_scoring() -> None:
    invoice = "发票号码42027007951000016已开具"
    assert eval_structure.redact_numbers(invoice) == "发票号码<REDACTED_NUM>已开具"
    short = "编号12345678901234仍保留"
    assert eval_structure.redact_numbers(short) == short

    # GT 已脱敏、预测未脱敏：对齐仍应成功
    mapping = eval_structure._align_lines(
        ["发票号码<REDACTED_NUM>已开具", "正文第二行"],
        ["发票号码42027007951000016已开具", "正文第二行"],
    )
    assert mapping == {0: 0, 1: 1}

    # 表格单元格两侧对称脱敏后仍命中
    gt_entry = {
        "pages": [],
        "table_cells": ["<REDACTED_NUM>", "税额"],
    }
    pred = {
        "pages": [
            {"lines": [], "roles": [], "levels": [], "table_cells": ["91320100686700301", "税额"]}
        ]
    }
    result = eval_structure.score_clip(gt_entry, pred)
    assert result["cell_tp"] == 2
    assert result["cell_gt"] == 2


def test_cell_counts_match_unicode_minus_to_ascii_hyphen() -> None:
    acc = eval_structure._cell_counts(["-0.1284", "-0.1284"], ["\u22120.1284", "\u22120.1284"])
    assert acc["cell_tp"] == 2
    assert acc["cell_gt"] == 2
    assert acc["cell_pred"] == 2
    assert acc["cell_dist"] == 0
