"""单元格级 CER / 单元格 F1 口径：只比单元格，切分差异不再算成错字。"""

from __future__ import annotations

from tools.eval_table_cer import (
    _trim_empty,
    cell_cer,
    edit_distance,
    informative,
    informative_cell,
    load_truth_shape,
)

trim_empty = _trim_empty


def test_edit_distance_basic():
    assert edit_distance("abc", "abc") == 0
    assert edit_distance("", "abc") == 3
    assert edit_distance("abc", "") == 3
    assert edit_distance("可信数据空间", "可信数据空问") == 1


def test_informative_drops_whitespace():
    assert informative(" 基本 要素\n") == "基本要素"


def test_informative_cell_excludes_short_and_numeric():
    """F1 两侧都只数有信息格：页码、序号的多吐少吐不算结构错误。"""
    assert informative_cell("行业类型") is True
    assert informative_cell("1") is False
    assert informative_cell("42") is False
    assert informative_cell(" 数") is False
    assert informative_cell(" 数 据 ") is True


def test_cell_cer_is_zero_for_identical_cells():
    truth = ["行业类型", "数量", "高质量数据集描述"]
    scores = cell_cer(truth, list(truth))
    assert scores["cer"] == 0.0
    assert scores["recall"] == 1.0
    assert scores["precision"] == 1.0
    assert scores["f1"] == 1.0


def test_cell_cer_ignores_split_differences():
    """同一格被拆成两段时，只要拼回去能对上，CER 就不该爆。"""
    truth = ["可信数据空间应提供参与方注册以及审核能力"]
    predicted = ["可信数据空间应提供参与方注册", "以及审核能力"]
    scores = cell_cer(truth, predicted)
    # 只与其中一段对比：编辑距离仍按缺口计错，但不会把「两段」当成两个错格叠加
    assert scores["cer"] < 1.0
    # 被拆出来的第二段算假阳性，因此 precision 低于 1
    assert scores["recall"] == 1.0
    assert round(scores["precision"], 4) == 0.5
    assert 0.6 < scores["f1"] < 0.7


def test_cell_cer_counts_missing_cell_as_full_error():
    truth = ["行业类型", "数量"]
    scores = cell_cer(truth, ["行业类型"])
    assert scores["recall"] == 0.5
    # 「数量」两字全错，真值共 6 个字
    assert round(scores["cer"], 4) == round(2 / 6, 4)
    assert scores["precision"] == 1.0


def test_cell_cer_does_not_reuse_predictions():
    truth = ["数量", "数量"]
    scores = cell_cer(truth, ["数量"])
    assert scores["recall"] == 0.5
    assert scores["cer"] > 0


def test_cell_cer_precision_ignores_numeric_extras():
    """多吐一个纯数字格不该拉低 precision（页码/序号噪声）。"""
    truth = ["行业类型", "数量"]
    scores = cell_cer(truth, ["行业类型", "数量", "12"])
    assert scores["precision"] == 1.0
    assert scores["f1"] == 1.0


def test_cell_cer_empty_truth_is_perfect():
    scores = cell_cer([], ["随便", "两个"])
    assert scores["cer"] == 0.0
    assert scores["f1"] == 1.0


def test_trim_empty_drops_blank_border_rows_and_columns():
    """全空的行列不计入结构：find_tables 常把版面留白认成「最左一列空列」。"""
    rows = [
        ["", "数智云化水平", "比例"],
        ["", "", "署比例"],
        ["", "甲", "乙"],
    ]
    assert trim_empty(rows) == (3, 2)
    assert trim_empty([["", ""], ["", ""]]) == (0, 0)
    assert trim_empty([["甲", "乙"], ["丙", "丁"]]) == (2, 2)


def test_load_truth_shape_reads_verified_override(tmp_path):
    import json

    source = tmp_path / "sample.pdf"
    truth_dir = tmp_path / "truth"
    truth_dir.mkdir()
    (truth_dir / "sample#p3.json").write_text(
        json.dumps({"shape": [32, 4], "cells": ["地区", "北京"]}, ensure_ascii=False),
        encoding="utf-8",
    )
    assert load_truth_shape(truth_dir, source, 2) == (32, 4)
    assert load_truth_shape(truth_dir, source, 1) is None
    assert load_truth_shape(None, source, 2) is None
