"""OCR 质量门禁：置信度可复核，且如实声明其局限。"""

from __future__ import annotations

from convert_tool.domain.value_objects import OcrLine, OcrPage
from convert_tool.infrastructure.ocr.quality import (
    DEFAULT_THRESHOLD,
    LineQuality,
    OcrQualityReport,
    annotate_lines,
    assess,
    format_report,
)


def _page(lines: list[tuple[str, float]], page: int = 0) -> OcrPage:
    boxes = tuple(
        OcrLine(text=text, bbox=(0.0, float(i * 10), 100.0, float(i * 10 + 8)), confidence=conf)
        for i, (text, conf) in enumerate(lines)
    )
    return OcrPage(page=page, lines=tuple(text for text, _ in lines), boxes=boxes)


def test_assess_flags_low_confidence_lines():
    page = _page([("第一行", 0.99), ("身份证号 310521", 0.86), ("第三行", 0.95)])
    report = assess((page,), threshold=0.9)

    assert report.total_lines == 3
    assert report.low_count == 1
    assert report.low_lines[0].text == "身份证号 310521"
    assert report.low_ratio == 1 / 3


def test_assess_counts_all_lines_above_threshold_as_clean():
    page = _page([("a", 0.99), ("b", 0.95)])
    report = assess((page,), threshold=0.9)

    assert report.low_count == 0
    assert report.has_low is False
    assert report.minimum == 0.95


def test_assess_ignores_blank_lines():
    page = _page([("有效", 0.99), ("   ", 0.2)])
    report = assess((page,))

    assert report.total_lines == 1
    assert report.low_count == 0


def test_annotate_marks_only_low_lines():
    page = _page([("正常行", 0.99), ("低分行", 0.70)])
    report = assess((page,), threshold=0.9)

    result = annotate_lines("正常行\n低分行", report)

    assert result.splitlines()[0] == "正常行"
    assert result.splitlines()[1].startswith("[需复核 70%]")


def test_annotate_is_noop_without_low_lines():
    page = _page([("正常行", 0.99)])
    report = assess((page,), threshold=0.9)

    assert annotate_lines("正常行", report) == "正常行"


def test_report_states_its_limitation():
    """报告必须明确声明置信度不等于正确，避免用户误以为零风险。"""
    report = OcrQualityReport(
        threshold=DEFAULT_THRESHOLD,
        total_lines=1,
        lines=(LineQuality(page=0, text="x", confidence=0.5),),
    )

    text = format_report(report)

    assert "不等于正确" in text
    assert "整行漏识" in text


def _png(array) -> bytes:
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.fromarray(array).save(buffer, format="PNG")
    return buffer.getvalue()


def test_red_stamp_detection_and_suppression():
    import numpy as np

    from convert_tool.infrastructure.ocr.enhance import (
        has_red_stamp,
        red_ratio,
        suppress_red_stamp,
    )

    blank = np.full((200, 200, 3), 255, dtype=np.uint8)
    assert red_ratio(blank) == 0.0
    assert not has_red_stamp(_png(blank))
    # 无红章时原样返回（同一字节）
    assert suppress_red_stamp(_png(blank)) == _png(blank)

    stamped = blank.copy()
    stamped[50:150, 50:150] = [200, 30, 30]  # 红色方块
    assert has_red_stamp(_png(stamped))
    processed = suppress_red_stamp(_png(stamped))
    import io

    from PIL import Image

    restored = np.array(Image.open(io.BytesIO(processed)).convert("RGB"))
    # R 通道化后红色区域变灰（接近 200 的三通道相等），不再判为红
    assert not has_red_stamp(processed)
    assert np.array_equal(restored[100, 100], [200, 200, 200])


def test_choose_better_keeps_original_when_processed_worse():
    from convert_tool.domain.value_objects import OcrLine
    from convert_tool.infrastructure.ocr.enhance import choose_better, score_lines

    good = (OcrLine("第一行完整文字", confidence=0.99), OcrLine("第二行完整文字", confidence=0.95))
    worse = (OcrLine("第一行", confidence=0.4),)

    assert score_lines(good) > score_lines(worse)
    assert choose_better(good, worse) is good
    assert choose_better(worse, good) is good
