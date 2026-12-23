"""pdf_annotations：批注清单导出为 JSON。"""

from __future__ import annotations

import json

import pytest

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.operations.annotations_ops import export_annotations
from convert_tool.infrastructure.operations.edit_content import edit_pdf_content


def _annotated(tmp_path):
    import pymupdf

    source = tmp_path / "src.pdf"
    document = pymupdf.open()
    for _ in range(2):
        page = document.new_page(width=595, height=842)
        page.insert_text((72, 100), "hello", fontsize=12)
    document.save(str(source))
    document.close()
    annotated = tmp_path / "annotated.pdf"
    edit_pdf_content(
        [source],
        annotated,
        {
            "action": "annotate",
            "page": "1",
            "style": "freetext",
            "rect": "72,120,260,160",
            "content": "已审阅",
        },
    )
    return annotated


def test_export_annotations_writes_json_list(tmp_path):
    annotated = _annotated(tmp_path)
    target = tmp_path / "annotations.json"
    export_annotations([annotated], target, {})
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["page_count"] == 2
    assert payload["total"] == 1
    entry = payload["annotations"][0]
    assert entry["page"] == 1
    assert entry["type"] == "freetext"
    assert entry["content"] == "已审阅"
    assert len(entry["rect"]) == 4


def test_export_annotations_respects_page_selection_and_rejects_empty(tmp_path):
    import pymupdf

    annotated = _annotated(tmp_path)
    with pytest.raises(InvalidOperationInputError, match="没有批注"):
        export_annotations([annotated], tmp_path / "none.json", {"pages": "2"})
    plain = tmp_path / "plain.pdf"
    document = pymupdf.open()
    document.new_page()
    document.save(str(plain))
    document.close()
    with pytest.raises(InvalidOperationInputError, match="没有批注"):
        export_annotations([plain], tmp_path / "out.json", {})
    # 再给第 2 页加批注后按页筛选，只导出第 2 页
    more = tmp_path / "more.pdf"
    edit_pdf_content(
        [annotated],
        more,
        {"action": "annotate", "page": "2", "style": "highlight", "rect": "72,90,130,110"},
    )
    target = tmp_path / "page2.json"
    export_annotations([more], target, {"pages": "2"})
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert [item["page"] for item in payload["annotations"]] == [2]


def test_export_annotations_reports_original_filename(tmp_path):
    from convert_tool.infrastructure.operations.source_names import bind_source_names

    annotated = _annotated(tmp_path)
    stored = tmp_path / "006353a59c.pdf"
    annotated.rename(stored)
    target = tmp_path / "out.json"
    with bind_source_names([(stored, "客户合同批注.pdf")]):
        export_annotations([stored], target, {})
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert payload["source"] == "客户合同批注.pdf"
