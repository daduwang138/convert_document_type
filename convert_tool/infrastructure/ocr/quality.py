"""OCR 质量评估：把「哪一行拿不准」变成可见、可复核的信息。

置信度是模型的自评分，不是正确性证明。实测存在两类置信度管不到的错：
* 高置信度但内容错（印刷体被印章遮挡后仍返回 0.999）；
* 整行漏识（连 box 都没有，无从给分）。
因此本报告的定位是**提示复核范围**，而非正确性保证；证件号/金额/日期等
高价值字段必须对照原件人工核对。

零依赖：只消费 `OcrPage`（domain 值对象），不触达引擎与存储。
"""

from __future__ import annotations

from dataclasses import dataclass

from convert_tool.domain.value_objects import OcrPage

# 低于该置信度的行默认列入复核清单。
DEFAULT_THRESHOLD = 0.9


@dataclass(frozen=True)
class LineQuality:
    page: int
    text: str
    confidence: float

    @property
    def percent(self) -> str:
        return f"{self.confidence:.1%}"


@dataclass(frozen=True)
class OcrQualityReport:
    threshold: float
    total_lines: int
    lines: tuple[LineQuality, ...]

    @property
    def low_lines(self) -> tuple[LineQuality, ...]:
        return tuple(line for line in self.lines if line.confidence < self.threshold)

    @property
    def low_count(self) -> int:
        return len(self.low_lines)

    @property
    def low_ratio(self) -> float:
        return self.low_count / self.total_lines if self.total_lines else 0.0

    @property
    def average(self) -> float:
        return (
            sum(line.confidence for line in self.lines) / self.total_lines
            if self.total_lines
            else 1.0
        )

    @property
    def minimum(self) -> float:
        return min((line.confidence for line in self.lines), default=1.0)

    @property
    def has_low(self) -> bool:
        return self.low_count > 0


def assess(pages: tuple[OcrPage, ...], threshold: float = DEFAULT_THRESHOLD) -> OcrQualityReport:
    """按行汇总置信度，低于阈值的行进入复核清单。"""
    lines: list[LineQuality] = []
    for page in pages:
        for box in page.boxes:
            if not box.text.strip():
                continue
            lines.append(
                LineQuality(page=page.page, text=box.text.strip(), confidence=box.confidence)
            )
    return OcrQualityReport(threshold=threshold, total_lines=len(lines), lines=tuple(lines))


def annotate_lines(text: str, report: OcrQualityReport) -> str:
    """在低置信度行前插入复核标记；行文本未命中则保持原样。

    仅用于给人看的复核版文本，不要喂给下游解析（标记会污染内容）。
    """
    low = {line.text for line in report.low_lines}
    if not low:
        return text
    marked: list[str] = []
    for raw in text.splitlines():
        stripped = raw.strip()
        if stripped and stripped in low:
            confidence = next(line.confidence for line in report.low_lines if line.text == stripped)
            marked.append(f"[需复核 {confidence:.0%}] {raw}")
        else:
            marked.append(raw)
    return "\n".join(marked)


def format_report(report: OcrQualityReport, source: str = "") -> str:
    """人类可读的复核清单。"""
    header = f"OCR 质量报告{f'：{source}' if source else ''}"
    summary = (
        f"行数 {report.total_lines} · 平均置信度 {report.average:.1%} "
        f"· 最低 {report.minimum:.1%} · 低于 {report.threshold:.0%} 的行 "
        f"{report.low_count}（{report.low_ratio:.1%}）"
    )
    body = "\n".join(f"  p{line.page}  {line.percent}  {line.text}" for line in report.low_lines)
    if not report.has_low:
        body = "  （无低于阈值的行）"
    caveat = (
        "注意：置信度是模型自评，不等于正确。实测存在「高置信度但内容错」"
        "与「整行漏识」两类它发现不了的问题；证件号、金额、日期等高价值字段"
        "请对照原件人工核对。"
    )
    return f"{header}\n{summary}\n复核清单：\n{body}\n\n{caveat}"
