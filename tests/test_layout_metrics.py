"""版面相似度与 OCR CER 的指标函数单测。

指标本身也要能被验算，否则「IoU 0.43」「τ 0.99」只是在自证。
"""

from __future__ import annotations

import pytest

from tools.eval_layout_iou import iou, kendall_tau, line_position, match_pages, page_spans
from tools.eval_ocr_cer import edit_distance, line_cer


def test_iou_identical_and_disjoint():
    box = (0.1, 0.1, 0.5, 0.3)
    assert iou(box, box) == pytest.approx(1.0)
    assert iou(box, (0.6, 0.6, 0.9, 0.9)) == 0.0
    # 面积 0.4×0.2=0.08，位移 0.1 后交集 0.3×0.2=0.06 → IoU = 0.06/(0.16-0.06)
    assert iou(box, (0.2, 0.1, 0.6, 0.3)) == pytest.approx(0.06 / 0.1)


def test_kendall_tau_extremes():
    assert kendall_tau([0, 1, 2, 3], [0, 1, 2, 3]) == pytest.approx(1.0)
    assert kendall_tau([0, 1, 2, 3], [3, 2, 1, 0]) == pytest.approx(-1.0)
    assert kendall_tau([0, 1], [1, 0]) == pytest.approx(-1.0)
    assert kendall_tau([0], [0]) == pytest.approx(1.0)  # 样本不足时按一致处理


def test_page_spans_use_informative_chars():
    pages = [("甲乙\n丙", []), ("", []), ("丁戊", [])]
    assert page_spans(pages) == [(0, 3), (3, 3), (3, 5)]


def test_match_pages_tolerates_reflow():
    """源第 2 页的文字被推到目标第 3 页，仍应匹配上；一张目标页只分给一张源页。

    已知局限：多张源页被并进同一张目标页时，只有第一张能配上（这里源第 3 页落空），
    因为一对一分配不会把同一页算给两次——宁可少算，也不让页匹配率虚高。
    """
    source = [("A" * 100, []), ("B" * 100, []), ("C" * 100, [])]
    target = [("A" * 100, []), ("", []), ("B" * 100 + "C" * 100, [])]
    matches = match_pages(source, target)
    pairs = {source_index: target_index for source_index, target_index, _ in matches}
    assert pairs[0] == 0
    assert pairs[1] == 2  # B 被并到第 3 页，仍能对上
    assert len(matches) == 2  # 第 3 页只能用一次，源第 3 页落空
    assert 2 not in pairs


def test_line_position_perfect_and_shifted():
    """行位置分只用基线/行首/行宽三项，与字体描述符无关，可被手算验算。"""
    source = [
        {"key": "甲乙丙丁", "bx": 100.0, "by": 700.0, "width": 40.0, "size": 10.0},
        {"key": "戊己庚辛", "bx": 100.0, "by": 688.0, "width": 40.0, "size": 10.0},
    ]
    # 完全重合 → 1.0，两行都严格对齐
    assert line_position(source, list(source)) == pytest.approx((1.0, 1.0, 2))
    # 整页下移半行（pitch = 10×1.2 = 12，dy = 6 / 12 = 0.5）→ 纵向分归零，其余满分
    shifted = [dict(item, by=item["by"] - 6.0) for item in source]
    score, aligned, matched = line_position(source, shifted)
    assert score == pytest.approx(0.5)  # 0.5×0 + 0.25 + 0.25
    assert aligned == 0.0  # dy 0.5 > 0.15，不算严格对齐
    assert matched == 2


def test_line_position_missing_line_is_not_penalized():
    """目标页里找不到对应行时跳过而不是记 0 —— 公式/图内文字本来就没有对应文本行。"""
    source = [
        {"key": "甲乙丙丁", "bx": 100.0, "by": 700.0, "width": 40.0, "size": 10.0},
        {"key": "只在源里有", "bx": 100.0, "by": 688.0, "width": 40.0, "size": 10.0},
    ]
    target = [dict(source[0])]
    score, aligned, matched = line_position(source, target)
    assert matched == 1
    assert score == pytest.approx(1.0)
    assert aligned == 1.0


def test_edit_distance_basic():
    assert edit_distance("abc", "abc") == 0
    assert edit_distance("abc", "abd") == 1
    assert edit_distance("", "abc") == 3
    assert edit_distance("统计公报", "统计公告") == 1


def test_line_cer_matches_lines_regardless_of_order():
    """行序不同不算错，缺行才算错——这是行级 CER 与整页编辑距离的关键差别。"""
    truth = ["第一行内容", "第二行内容", "第三行内容"]
    hypothesis = ["第三行内容", "第一行内容", "第二行内容"]
    cer, match_rate = line_cer(hypothesis, truth)
    assert cer == pytest.approx(0.0)
    assert match_rate == pytest.approx(1.0)

    cer_missing, match_rate_missing = line_cer(["第一行内容"], truth)
    assert match_rate_missing == pytest.approx(1 / 3)
    assert cer_missing > 0.5  # 缺两行按全长计错
