"""DOCX 结构化解析：直接读取 Word 的样式层级与表格，精度高于 PDF 版启发式。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from convert_tool.domain.exceptions import ConversionError
from convert_tool.domain.value_objects import (
    Document,
    DocumentInsight,
    DocumentUnderstanding,
    InsightKind,
)

_KEY_VALUE = re.compile(r"^([^:：]{1,24})\s*[:：]\s*(.+?)\s*$")
_HEADING_LEVELS = {
    "heading 1": 1,
    "heading 2": 2,
    "heading 3": 3,
    "heading 4": 3,
    "title": 1,
    "subtitle": 2,
    "标题 1": 1,
    "标题 2": 2,
    "标题 3": 3,
}


def _heading_level(style_name: str | None) -> int:
    if not style_name:
        return 0
    return _HEADING_LEVELS.get(style_name.strip().lower(), 0)


class DocxUnderstandingProvider:
    """零依赖读取 .docx：Heading 样式 → 标题/章节，表格 → 表格条目。"""

    name = "docx-native"

    def __init__(self, storage: Any = None) -> None:
        self._storage = storage

    @property
    def available(self) -> bool:
        import importlib.util

        return importlib.util.find_spec("docx") is not None

    @property
    def formats(self) -> tuple[str, ...]:
        return ("docx",)

    def _resolve(self, document: Document) -> Path:
        if self._storage is None:
            raise ConversionError("DOCX 解析缺少存储解析器")
        return Path(self._storage.path_of(document))

    def parse(self, document: Document) -> DocumentUnderstanding:
        from docx import Document as DocxDocument

        path = self._resolve(document)
        source = DocxDocument(str(path))
        insights: list[DocumentInsight] = []

        for paragraph in source.paragraphs:
            text = " ".join(paragraph.text.split())
            if not text:
                continue
            level = _heading_level(getattr(paragraph.style, "name", None))
            if level == 1:
                insights.append(DocumentInsight(InsightKind.TITLE, text, 0))
                continue
            if level >= 2:
                insights.append(DocumentInsight(InsightKind.SECTION, text, 0))
                continue
            match = _KEY_VALUE.match(text)
            if match:
                insights.append(
                    DocumentInsight(
                        InsightKind.KEY_VALUE,
                        text,
                        0,
                        key=match.group(1).strip(),
                        value=match.group(2).strip(),
                    )
                )
                continue
            insights.append(DocumentInsight(InsightKind.PARAGRAPH, text, 0))

        for index, table in enumerate(source.tables, start=1):
            rows = len(table.rows)
            columns = len(table.columns)
            insights.append(
                DocumentInsight(
                    InsightKind.TABLE,
                    f"表格 {index}",
                    0,
                    note=f"{rows} 行 × {columns} 列",
                )
            )

        counts: dict[str, int] = {}
        for item in insights:
            counts[item.kind.value] = counts.get(item.kind.value, 0) + 1
        summary = (
            f"[{self.name}] {len(insights)} 条结构化条目"
            + "（"
            + " / ".join(f"{key} {value}" for key, value in sorted(counts.items()))
            + "）"
        )
        warnings: list[str] = []
        if not insights:
            warnings.append("文档没有可解析的段落或表格")
        return DocumentUnderstanding(
            page_count=1,
            provider=self.name,
            summary=summary,
            insights=tuple(insights),
            warnings=tuple(warnings),
        )
