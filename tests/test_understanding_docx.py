"""DOCX 结构化解析：样式层级、键值与表格。"""

from __future__ import annotations

import io

import pytest

from convert_tool.application.dto import SourceContent
from convert_tool.application.use_cases.understanding import ParseDocumentUseCase
from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from convert_tool.infrastructure.understanding.docx_provider import DocxUnderstandingProvider

pytest.importorskip("docx")


def _docx_bytes() -> bytes:
    from docx import Document

    document = Document()
    document.add_heading("合同标题", level=1)
    document.add_heading("第一条 定义", level=2)
    document.add_paragraph("这是正文段落。")
    document.add_paragraph("甲方：某公司")
    table = document.add_table(rows=2, cols=3)
    for index, value in enumerate(("A", "B", "C")):
        table.cell(0, index).text = value
    stream = io.BytesIO()
    document.save(stream)
    return stream.getvalue()


def test_docx_provider_extracts_structure(tmp_path):
    storage = LocalFileStorage(tmp_path)
    provider = DocxUnderstandingProvider(storage)
    document = storage.store_upload("report.docx", io.BytesIO(_docx_bytes()))

    result = provider.parse(document)

    assert provider.formats == ("docx",)
    assert result.provider == "docx-native"
    kinds = [item.kind.value for item in result.insights]
    assert kinds == ["title", "section", "paragraph", "key_value", "table"]
    key_value = next(item for item in result.insights if item.kind.value == "key_value")
    assert key_value.key == "甲方" and key_value.value == "某公司"
    table = next(item for item in result.insights if item.kind.value == "table")
    assert "2 行 × 3 列" == table.note


def test_parse_use_case_routes_docx_to_docx_provider(tmp_path):
    storage = LocalFileStorage(tmp_path)
    use_case = ParseDocumentUseCase(storage, [DocxUnderstandingProvider(storage)])
    sources = [SourceContent("report.docx", io.BytesIO(_docx_bytes()), 0)]

    snapshot = use_case.execute(sources)

    assert snapshot.provider == "docx-native"
    assert any(item.kind == "title" for item in snapshot.insights)


def test_parse_use_case_rejects_unsupported_format(tmp_path):
    storage = LocalFileStorage(tmp_path)
    use_case = ParseDocumentUseCase(storage, [DocxUnderstandingProvider(storage)])
    sources = [SourceContent("notes.txt", io.BytesIO(b"hello"), 0)]

    with pytest.raises(InvalidOperationInputError, match="只接受"):
        use_case.execute(sources)


def test_parse_use_case_needs_backend_for_format(tmp_path):
    """只有 DOCX 后端时，PDF 解析应给出明确缺失提示而不是静默返回空。"""
    from convert_tool.domain.exceptions import DomainError

    storage = LocalFileStorage(tmp_path)
    use_case = ParseDocumentUseCase(storage, [DocxUnderstandingProvider(storage)])
    sources = [SourceContent("doc.pdf", io.BytesIO(b"%PDF-1.4\n"), 0)]

    with pytest.raises(DomainError, match="PDF"):
        use_case.execute(sources)
