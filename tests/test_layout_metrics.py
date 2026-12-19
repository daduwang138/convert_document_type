"""版面相似度与 OCR CER 的指标函数单测。

指标本身也要能被验算，否则「IoU 0.43」「τ 0.99」只是在自证。
"""

from __future__ import annotations

import pytest

from tools.eval_layout_iou import (
    clip_pdf_pages,
    iou,
    kendall_tau,
    line_position,
    match_pages,
    page_lines,
    page_spans,
)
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


def test_page_lines_measure_visible_ink_not_padding_spaces():
    """行首/行尾空白不是可见墨迹：同一可见文字有无填充空格都应按字形范围计。"""
    pymupdf = pytest.importorskip("pymupdf")
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((100, 100), "ABC")
    page.insert_text((100, 130), "ABC   ")
    page.insert_text((100, 160), "   DEF")
    page.insert_text((160, 190), "DEF")
    rows = page_lines(page)
    document.close()
    by_key: dict[str, list[dict]] = {}
    for row in rows:
        by_key.setdefault(row["key"], []).append(row)
    assert len(by_key["ABC"]) == 2
    assert len(by_key["DEF"]) == 2
    # 行尾空格不影响起点/宽度（两行都从 x=100 画）
    first, second = by_key["ABC"]
    assert first["bx"] == pytest.approx(second["bx"], abs=0.5)
    assert first["width"] == pytest.approx(second["width"], abs=0.5)
    # 行首空格只推进可见字形起点，不把空白算进行宽
    first, second = by_key["DEF"]
    assert first["width"] == pytest.approx(second["width"], abs=0.5)
    # 行首三个空格的起点应推进到 x>100，而不是把首个可见字形算回 x=100
    assert min(first["bx"], second["bx"]) > 100.5
    assert max(first["bx"], second["bx"]) == pytest.approx(160.0, abs=0.5)


def test_page_lines_ignore_anomalous_fallback_glyph_bbox() -> None:
    """回退字体的 Math 符号 bbox 可能被撑到整行大小，不能拿它当可见墨迹宽度。"""
    chars = [
        {
            "c": "t",
            "origin": (242.64, 652.01),
            "bbox": (242.64, 643.77, 244.87, 654.47),
        },
        {
            "c": "∥",
            "origin": (246.24, 649.49),
            "bbox": (237.53, 615.06, 262.37, 676.71),
        },
        {
            "c": "2",
            "origin": (252.72, 645.05),
            "bbox": (252.72, 636.69, 256.74, 647.51),
        },
    ]
    raw = {
        "blocks": [
            {
                "type": 0,
                "lines": [
                    {
                        "spans": [
                            {"size": 8.05, "chars": [chars[0]]},
                            {"size": 11.05, "chars": [chars[1]]},
                            {"size": 8.05, "chars": [chars[2]]},
                        ]
                    }
                ],
            }
        ]
    }

    class _Page:
        def get_text(self, kind: str):
            assert kind == "rawdict"
            return raw

    rows = page_lines(_Page())
    assert len(rows) == 1
    assert rows[0]["bx"] == pytest.approx(242.64)
    assert rows[0]["width"] == pytest.approx(14.10, abs=0.05)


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


def test_line_position_repeated_short_keys_match_by_geometry():
    """公式页反复出现的同名变量不能按出现顺序硬配，应按几何位置一一对应。"""
    source = [
        {"key": "t", "bx": 100.0, "by": 100.0, "width": 6.0, "size": 10.0},
        {"key": "t", "bx": 100.0, "by": 124.0, "width": 6.0, "size": 10.0},
    ]
    # 目标提取顺序因上下标/定位框与源不同而颠倒，但坐标一一对应。
    target = [dict(source[1]), dict(source[0])]
    score, aligned, matched = line_position(source, target)
    assert matched == 2
    assert score == pytest.approx(1.0)
    assert aligned == 1.0


def test_line_position_does_not_reuse_one_target_for_many_sources():
    """目标行数不足时，多出的源行不匹配，而不是重复配到同一个目标上。"""
    source = [
        {"key": "0", "bx": 100.0, "by": 100.0, "width": 6.0, "size": 10.0},
        {"key": "0", "bx": 100.0, "by": 124.0, "width": 6.0, "size": 10.0},
        {"key": "0", "bx": 100.0, "by": 148.0, "width": 6.0, "size": 10.0},
    ]
    target = [dict(source[0])]
    _score, aligned, matched = line_position(source, target)
    assert matched == 1
    assert aligned == 1.0


def test_line_position_prefix_fallback_still_works():
    """整行被合并时退回行首 8 字，且目标前缀唯一才匹配。"""
    source = [
        {"key": "甲乙丙丁戊己庚辛壬癸", "bx": 100.0, "by": 700.0, "width": 80.0, "size": 10.0},
    ]
    target = [
        {
            "key": "甲乙丙丁戊己庚辛壬癸后续被合并的文字",
            "bx": 100.0,
            "by": 700.0,
            "width": 120.0,
            "size": 10.0,
        }
    ]
    score, aligned, matched = line_position(source, target)
    assert matched == 1
    # 行宽差 50%，宽度项失分；但纵向/横向完全一致，仍有 0.75 分且不算严格对齐。
    assert score == pytest.approx(0.75)
    assert aligned == 0.0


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


def test_clip_pdf_pages_only_when_source_longer(tmp_path):
    """max_pages 必须在转换前物理截断，保证源/转换/回导是同一页范围。"""
    pymupdf = pytest.importorskip("pymupdf")
    source = tmp_path / "five.pdf"
    document = pymupdf.open()
    for _ in range(5):
        page = document.new_page()
        page.insert_text((50, 80), "page content")
    document.save(source)
    document.close()

    clipped, original_pages = clip_pdf_pages(source, tmp_path, 2)
    assert original_pages == 5
    assert clipped != source
    check = pymupdf.open(clipped)
    assert check.page_count == 2
    check.close()

    unchanged, original_pages = clip_pdf_pages(source, tmp_path, 10)
    assert unchanged == source
    assert original_pages == 5


def test_short_lines_use_absolute_width_tolerance():
    """2 字公式碎片的行宽只有 9–10 pt，5% 相对阈值不到 0.5 pt（低于测量噪声），
    这时必须按 1.5 pt 绝对容差判，否则同一行会被记成「行宽差 15%」。"""
    source = [
        {"key": "∥2", "bx": 100.0, "by": 200.0, "width": 9.7, "size": 10.9},
        {"key": "abcdef", "bx": 100.0, "by": 220.0, "width": 40.0, "size": 10.0},
    ]
    # 短行宽 10.4（差 0.7 pt = 7.2%，相对判不过、绝对判得过）
    target = [
        {"key": "∥2", "bx": 100.0, "by": 200.0, "width": 10.4, "size": 11.0},
        # 长行同样 7.2% 的相对偏差必须仍然判不过（40 → 42.9 pt）
        {"key": "abcdef", "bx": 100.0, "by": 220.0, "width": 42.9, "size": 10.0},
    ]
    score, aligned, matched = line_position(source, target)
    assert matched == 2
    assert aligned == pytest.approx(0.5)  # 只有短行算严格对齐
    # 短行 dw 分项按 0.7/3.0 给到 0.94 分，长行按 2.9/4.0 给到 0.28 分
    assert score == pytest.approx(0.881, abs=0.01)
