"""单元格级 CER 口径：只比单元格，切分差异不再算成错字。"""

from __future__ import annotations

from tools.eval_table_cer import cell_cer, edit_distance, informative


def test_edit_distance_basic():
    assert edit_distance("abc", "abc") == 0
    assert edit_distance("", "abc") == 3
    assert edit_distance("abc", "") == 3
    assert edit_distance("可信数据空间", "可信数据空问") == 1


def test_informative_drops_whitespace():
    assert informative(" 基本 要素\n") == "基本要素"


def test_cell_cer_is_zero_for_identical_cells():
    truth = ["行业类型", "数量", "高质量数据集描述"]
    cer, matched = cell_cer(truth, list(truth))
    assert cer == 0.0
    assert matched == 1.0


def test_cell_cer_ignores_split_differences():
    """同一格被拆成两段时，只要拼回去能对上，CER 就不该爆。"""
    truth = ["可信数据空间应提供参与方注册以及审核能力"]
    predicted = ["可信数据空间应提供参与方注册", "以及审核能力"]
    cer, _ = cell_cer(truth, predicted)
    # 只与其中一段对比：编辑距离仍按缺口计错，但不会把「两段」当成两个错格叠加
    assert cer < 1.0


def test_cell_cer_counts_missing_cell_as_full_error():
    truth = ["行业类型", "数量"]
    cer, matched = cell_cer(truth, ["行业类型"])
    assert matched == 0.5
    # 「数量」两字全错，真值共 6 个字
    assert round(cer, 4) == round(2 / 6, 4)


def test_cell_cer_does_not_reuse_predictions():
    truth = ["数量", "数量"]
    cer, matched = cell_cer(truth, ["数量"])
    assert matched == 0.5
    assert cer > 0
