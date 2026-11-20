"""解析结果导出为可编辑 Word。"""

from __future__ import annotations

import io
import zipfile

from convert_tool.application.dto import DocumentInsightSnapshot, UnderstandingExportRequest
from convert_tool.application.use_cases.understanding_export import ExportUnderstandingDocxUseCase


def _text(docx_bytes: bytes) -> str:
    from docx import Document

    document = Document(io.BytesIO(docx_bytes))
    return "\n".join(paragraph.text for paragraph in document.paragraphs)


def test_export_docx_contains_structured_content():
    insights = (
        DocumentInsightSnapshot("title", "合同标题", 0),
        DocumentInsightSnapshot("section", "第一条 定义", 0),
        DocumentInsightSnapshot("paragraph", "正文段落", 1),
        DocumentInsightSnapshot("key_value", "甲方：某公司", 1, key="甲方", value="某公司"),
        DocumentInsightSnapshot("table", "表格区域", 2, note="疑似三列表格"),
        DocumentInsightSnapshot("formula", "疑似公式", 2, note="行内公式"),
    )
    content = ExportUnderstandingDocxUseCase().execute(
        UnderstandingExportRequest(
            insights=insights, review_notes="请核对甲方名称", source_name="合同.pdf"
        )
    )

    assert content[:2] == b"PK"  # 有效 docx
    text = _text(content)
    assert "合同标题" in text
    assert "第一条 定义" in text
    assert "正文段落" in text
    assert "甲方：某公司" in text
    assert "[表格区域]" in text
    assert "[疑似公式]" in text
    assert "请核对甲方名称" in text


def test_export_docx_empty_insights_still_valid():
    content = ExportUnderstandingDocxUseCase().execute(UnderstandingExportRequest())
    assert content[:2] == b"PK"
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        assert "word/document.xml" in archive.namelist()
