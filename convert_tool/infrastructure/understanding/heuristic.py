from __future__ import annotations

import re
from collections import Counter

from convert_tool.domain.ports import DocumentAnalyzer
from convert_tool.domain.value_objects import (
    Document,
    DocumentInsight,
    DocumentUnderstanding,
    InsightKind,
    RegionKind,
)

_SECTION = re.compile(
    r"^(?:\d+(?:\.\d+)*|[一二三四五六七八九十]+)[、.)\s]\s*(\S.*)$"
)
_KEY_VALUE = re.compile(r"^([^:：]{1,24})\s*[:：]\s*(.+?)\s*$")


def _overlaps(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
) -> bool:
    return not (
        a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]
    )


class HeuristicUnderstandingProvider:
    """零依赖结构化解析：基于版面区域与文本块做保守启发式抽取。

    不声称语义理解；输出供人工校对的候选条目，可被 AI 模型实现无缝替换。
    """

    name = "heuristic"

    def __init__(self, analyzer: DocumentAnalyzer) -> None:
        self._analyzer = analyzer

    @property
    def available(self) -> bool:
        return True

    def parse(self, document: Document) -> DocumentUnderstanding:
        analysis = self._analyzer.analyze(document)
        insights: list[DocumentInsight] = []

        for region in analysis.regions:
            if region.kind is RegionKind.TABLE:
                insights.append(
                    DocumentInsight(
                        InsightKind.TABLE, "表格区域", region.page, region.bbox
                    )
                )
            elif region.kind is RegionKind.FORMULA:
                insights.append(
                    DocumentInsight(
                        InsightKind.FORMULA,
                        "疑似公式",
                        region.page,
                        region.bbox,
                        note=region.note,
                    )
                )
            elif region.kind is RegionKind.IMAGE:
                insights.append(
                    DocumentInsight(
                        InsightKind.IMAGE, "图像区域", region.page, region.bbox
                    )
                )

        header_footers = [
            region.bbox for region in analysis.regions
            if region.kind is RegionKind.HEADER_FOOTER
        ]
        for block in analysis.blocks:
            if block.kind == "image":
                continue
            if any(_overlaps(block.bbox, box) for box in header_footers):
                continue
            text = " ".join(block.text.split())
            if not text:
                continue
            bbox = block.bbox
            match = _KEY_VALUE.match(text)
            if match:
                insights.append(
                    DocumentInsight(
                        InsightKind.KEY_VALUE,
                        text,
                        block.page,
                        bbox,
                        key=match.group(1).strip(),
                        value=match.group(2).strip(),
                    )
                )
                continue
            if _SECTION.match(text):
                kind = InsightKind.SECTION
            elif (
                block.page == 0
                and bbox[1] < 150
                and len(text) < 60
                and not text.endswith(("。", ".", "；", ";"))
            ):
                kind = InsightKind.TITLE
            else:
                kind = InsightKind.PARAGRAPH
            insights.append(DocumentInsight(kind, text, block.page, bbox))

        counts = Counter(item.kind.value for item in insights)
        summary = (
            f"[{self.name}] {analysis.page_count} 页，{len(insights)} 条结构化条目"
            + "（"
            + " / ".join(f"{key} {value}" for key, value in sorted(counts.items()))
            + "）"
        )
        warnings: list[str] = []
        if analysis.needs_ocr:
            warnings.append(
                "文档含无文本层的扫描页，解析结果可能不完整，建议先执行 OCR"
            )
        return DocumentUnderstanding(
            page_count=analysis.page_count,
            provider=self.name,
            summary=summary,
            insights=tuple(insights),
            warnings=tuple(warnings),
        )
