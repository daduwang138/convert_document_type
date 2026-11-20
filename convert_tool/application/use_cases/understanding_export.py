"""把已校对的解析条目导出为可编辑 Word。"""

from __future__ import annotations

from convert_tool.application.dto import UnderstandingExportRequest
from convert_tool.domain.value_objects import InsightKind

_KIND_LABEL = {
    InsightKind.TABLE: "表格区域",
    InsightKind.FORMULA: "疑似公式",
    InsightKind.IMAGE: "图像区域",
}


class ExportUnderstandingDocxUseCase:
    """按页码与类型把 insights 写成结构化 DOCX 字节。"""

    def execute(self, request: UnderstandingExportRequest) -> bytes:
        from io import BytesIO

        from docx import Document
        from docx.shared import Pt

        document = Document()
        document.add_heading(request.source_name, level=0)

        for insight in request.insights:
            kind = (
                InsightKind(insight.kind)
                if insight.kind in InsightKind._value2member_map_
                else None
            )
            text = insight.text.strip()
            if insight.key and insight.value:
                paragraph = document.add_paragraph()
                paragraph.add_run(f"{insight.key}：").bold = True
                paragraph.add_run(insight.value)
            elif kind is InsightKind.TITLE:
                document.add_heading(text, level=1)
            elif kind is InsightKind.SECTION:
                document.add_heading(text, level=2)
            elif kind in (InsightKind.TABLE, InsightKind.FORMULA, InsightKind.IMAGE):
                paragraph = document.add_paragraph()
                label = _KIND_LABEL.get(kind, kind.value)
                run = paragraph.add_run(f"[{label}] ")
                run.bold = True
                run.font.size = Pt(10)
                paragraph.add_run(f"{text}（第 {insight.page + 1} 页）")
                if insight.note:
                    paragraph.add_run(f" — {insight.note}")
            elif text:
                paragraph = document.add_paragraph(text)
                page_run = paragraph.add_run(f"  [第 {insight.page + 1} 页]")
                page_run.font.size = Pt(9)

        if request.review_notes.strip():
            document.add_heading("校对备注", level=1)
            for line in request.review_notes.splitlines():
                document.add_paragraph(line)

        stream = BytesIO()
        document.save(stream)
        return stream.getvalue()
