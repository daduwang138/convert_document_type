"""P1-06 评测脚本评分与防自评护栏单元测试。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from convert_tool.infrastructure.document_ir.model import Box, CharBox, Line, Source
from tools.eval_headings_lists import (
    evaluate_line_set_gt,
    map_out_line_indices,
    score_labels,
)


def _line(x0: float, y0: float, x1: float, y1: float) -> Line:
    return Line(
        chars=(
            CharBox(
                text="甲",
                box=Box(x0, y0, x1, y1),
                origin=(x0, y1),
                source=Source.TEXT_LAYER,
                font="SimSun",
                size=y1 - y0,
                confidence=None,
                size_is_estimated=False,
            ),
        )
    )


def test_map_out_line_indices_and_evaluate_line_set_gt_metrics() -> None:
    orig_boxes = [
        (40.0, 80.0, 300.0, 90.8),
        (40.0, 96.0, 280.0, 106.8),
        (40.0, 150.0, 250.0, 160.8),
    ]
    # 一个预测块覆盖第 0、1 行，一个预测块覆盖第 2 行（角色判为列表而非标题）
    assert map_out_line_indices(
        [_line(40, 80, 300, 90.8), _line(40, 96, 280, 106.8)], orig_boxes
    ) == frozenset({0, 1})
    assert map_out_line_indices([_line(40, 150, 250, 160.8)], orig_boxes) == frozenset({2})

    gt_pages = [
        {
            "audit_pos": 0,
            "gt_items": [
                {
                    "kind": "heading",
                    "level": 2,
                    "line_idxs": [0, 1],
                    "lines_text": ["甲标题一", "标题二"],
                },
                {"kind": "heading", "level": 1, "line_idxs": [2], "lines_text": ["乙标题"]},
            ],
            "gt_items_table_scope": [],
            "orig_line_texts": ["甲标题一", "标题二", "乙标题"],
        }
    ]
    preds = {
        0: [
            {
                "lines": [0, 1],
                "kind": "heading",
                "level": 2,
                "list_level": 0,
                "text": "甲标题一 标题二",
            },
            {"lines": [2], "kind": "list_item", "level": 1, "list_level": 0, "text": "乙标题"},
        ]
    }
    res = evaluate_line_set_gt(gt_pages, preds)
    m = res["combined_text"]["heading"]
    # 第一个 H 严格 TP 且层级对；第二个 H 被误判为列表 -> 严格 FP（列表域）与 FN
    assert m["n_gt"] == 2 and m["n_pred"] == 1
    assert m["strict"]["tp"] == 1 and m["strict"]["fn"] == 1 and m["strict"]["fp"] == 0
    assert m["lvl_strict_all_gt"] == 0.5 and m["lvl_strict_tp"] == 1.0
    lm = res["combined_text"]["list_item"]
    assert lm["n_gt"] == 0 and lm["strict"]["fp"] == 1
    # combined_all 会纳入 table_scope 项
    gt_pages[0]["gt_items_table_scope"] = [
        {"kind": "list_item", "level": 0, "line_idxs": [3], "lines_text": ["表内"]}
    ]
    res_all = evaluate_line_set_gt(gt_pages, preds)
    assert res_all["combined_all"]["list_item"]["n_gt"] == 1
    assert res_all["combined_text"]["list_item"]["n_gt"] == 0


def test_committed_p106_gt_and_ledger_redacted_and_complete() -> None:
    base = Path(__file__).resolve().parents[1] / "docs" / "baselines"
    gt_path = base / "20261230_p106_combined_gt.json"
    ev_path = base / "20261230_p106_eval.json"
    ld_path = base / "20261230_p106_failure_ledger.json"
    raw = gt_path.read_text(encoding="utf-8")
    import re

    assert not re.search(r"\d{17}[\dXx]", raw), "入库 GT 不应包含 18 位证件号码"
    json.loads(raw)
    ev = json.loads(ev_path.read_text(encoding="utf-8"))
    ledger = json.loads(ld_path.read_text(encoding="utf-8"))

    # 入库 GT 文本域 GT 数量满足验收 ≥200 门槛
    ct = ev["combined_text"]
    assert ct["heading"]["n_gt"] >= 200 and ct["list_item"]["n_gt"] >= 200
    assert ct["heading"]["strict"]["precision"] >= 0.9
    assert ct["heading"]["lvl_strict_all_gt"] >= 0.9
    assert ct["list_item"]["strict"]["f1"] >= 0.9

    # 台账三分类合法，且所有主口径残余误差条数汇总与 coverage_check 一致
    valid_cats = {"product_defect", "eval_calibration", "residual_closed"}
    entries = ledger["entries"]
    assert entries and all(e["category"] in valid_cats and e["sample_count"] > 0 for e in entries)
    for k in (
        "heading_fp",
        "heading_fn",
        "heading_wrong_level",
        "list_strict_fp",
        "list_strict_fn",
    ):
        s = sum(e["counts"][k] for e in entries)
        assert s == ledger["coverage_check"]["expected_totals"][k]
        assert s == ledger["coverage_check"]["covered_totals"][k]


def _mini_audit() -> dict:
    # 1 页 4 个候选：B0 预测 H1（GT 真标题 L1，对）、B1 预测 H1（GT 真标题但应 L2，类别对层级错）、
    # C2 预测 body（GT 列表项，FN）、L3 预测 list_item（GT body 正文，FP）
    return {
        "version": "test",
        "page_count": 1,
        "candidate_count": 4,
        "pages": [
            {
                "audit_pos": 0,
                "page_key": "u#p1",
                "source_group": "slice",
                "candidates": [
                    {
                        "cid": "u#p1#c0",
                        "local_id": 0,
                        "pred_kind": "heading",
                        "pred_level": 1,
                        "pred_list_level": 0,
                        "text": "一、总则",
                        "box": [50, 80, 200, 95],
                    },
                    {
                        "cid": "u#p1#c1",
                        "local_id": 1,
                        "pred_kind": "heading",
                        "pred_level": 1,
                        "pred_list_level": 0,
                        "text": "（一）范围",
                        "box": [50, 110, 200, 125],
                    },
                    {
                        "cid": "u#p1#c2",
                        "local_id": 2,
                        "pred_kind": "body",
                        "pred_level": 0,
                        "pred_list_level": 0,
                        "text": "• 子要点",
                        "box": [60, 140, 200, 155],
                    },
                    {
                        "cid": "u#p1#c3",
                        "local_id": 3,
                        "pred_kind": "list_item",
                        "pred_level": 0,
                        "pred_list_level": 0,
                        "text": "普通句子并非列表",
                        "box": [50, 170, 400, 185],
                    },
                ],
            }
        ],
    }


def test_score_rejects_unverified_template() -> None:
    audit = _mini_audit()
    template = {
        "pages": [
            {
                "audit_pos": 0,
                "verified": False,
                "labels": {str(i): {"gt_kind": "heading"} for i in range(4)},
                "extra_gt": [],
            }
        ]
    }
    res = score_labels(audit, template)
    assert res["ok"] is False and res["unverified_pages"] == [0]


def test_score_computes_exact_tp_fp_fn_and_level_metrics() -> None:
    audit = _mini_audit()
    labels: dict[str, Any] = {
        "reviewer_type": "unit_test",
        "pages": [
            {
                "audit_pos": 0,
                "verified": True,
                "labels": {
                    "0": {"gt_kind": "heading", "gt_level": 1},
                    "1": {"gt_kind": "heading", "gt_level": 2},
                    "2": {"gt_kind": "list_item", "gt_list_level": 0},
                    "3": {"gt_kind": "body"},
                },
                # 另有一条未框出的小节标题 -> extra FN，计入全量标题分母
                "extra_gt": [{"kind": "heading", "level": 2, "text": "（二）未框出标题"}],
            }
        ],
    }
    res = score_labels(audit, labels)
    assert res["ok"] is True
    h = res["strict_clean_block_metrics"]["headings"]
    assert res["scope"]["gt_heading_count"] == 3
    assert (h["tp"], h["fp"], h["fn"]) == (2, 0, 1)
    assert h["precision"] == 1.0 and h["recall"] == round(2 / 3, 4)
    # 层级严格正确数：只有 id0 层级对 => 1/3；干净检出 TP 中层级别对 => 1/2
    assert h["level_acc_strict_all_gt"] == round(1 / 3, 4)
    assert h["level_acc_among_clean_tp"] == 0.5
    # span_ok=False 时严格口径扣掉该 TP，纯角色口径仍保留
    labels["pages"][0]["labels"]["0"]["span_ok"] = False
    res2 = score_labels(audit, labels)
    assert res2["strict_clean_block_metrics"]["headings"]["tp"] == 1
    assert res2["role_only_metrics"]["headings"]["tp"] == 2

    ls = res["strict_clean_block_metrics"]["lists"]
    # GT 列表 1（id2 漏检 FN），id3 预测列表但 GT 为正文 FP
    assert (ls["tp"], ls["fp"], ls["fn"]) == (0, 1, 1)
    assert ls["f1"] == 0.0
    assert res["scope"]["sample_size_satisfied"] is False
