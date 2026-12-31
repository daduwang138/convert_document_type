"""Word 产物结构评测：统计口径、产物形态分类与汇总。"""

from __future__ import annotations

from pathlib import Path

from tools import eval_docx_structure


def _make_pdf(path: Path, pages: int = 1) -> None:
    import pymupdf

    document = pymupdf.open()
    for index in range(pages):
        page = document.new_page(width=400, height=500)
        page.insert_text((40, 80), f"Page {index + 1} heading", fontsize=18)
        page.insert_text((40, 120), "Body text line for structure inspection", fontsize=11)
    document.save(str(path))
    document.close()


def test_inspect_counts_structure_of_editable_document(tmp_path):
    from docx import Document

    document = Document()
    document.add_paragraph("Section title", style="Heading 1")
    document.add_paragraph("First bullet", style="List Bullet")
    document.add_paragraph("Second bullet", style="List Number")
    document.add_paragraph("A plain body paragraph")
    table = document.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Name"
    table.cell(0, 1).text = "Value"
    table.cell(1, 0).text = "Alpha"
    table.cell(1, 1).text = "1"
    target = tmp_path / "editable.docx"
    document.save(str(target))

    result = eval_docx_structure.inspect_docx(target)

    assert result["kind"] == "reflow"
    assert result["editable_ratio"] == 1.0
    assert result["textboxes"] == 0
    # 标题 1 + 列表 2 + 正文 1 + 单元格 4
    assert result["body_paragraphs"] == 8
    assert result["heading_paragraphs"] == 1
    assert result["list_items"] == 2
    assert result["tables"] == 1
    assert result["table_rows"] == 2


def test_inspect_classifies_fixed_layout_as_not_editable(tmp_path):
    from convert_tool.infrastructure.converters.pdf_fixed_layout import build_fixed_layout

    pdf = tmp_path / "two.pdf"
    _make_pdf(pdf, pages=2)
    target = tmp_path / "fixed.docx"
    build_fixed_layout(pdf, target)

    result = eval_docx_structure.inspect_docx(target)

    assert result["kind"] == "fixed"
    assert result["textboxes"] > 0
    assert result["textbox_paragraphs"] == result["textboxes"]
    assert result["body_paragraphs"] == 0
    assert result["editable_ratio"] == 0.0
    assert result["chars"] > 0


def test_inspect_classifies_page_images_as_raster(tmp_path):
    from convert_tool.infrastructure.converters.pdf_fixed_layout import build_page_image_docx

    pdf = tmp_path / "one.pdf"
    _make_pdf(pdf, pages=1)
    target = tmp_path / "raster.docx"
    build_page_image_docx(pdf, target)

    result = eval_docx_structure.inspect_docx(target)

    assert result["kind"] == "raster"
    assert result["chars"] == 0
    assert result["images"] >= 1
    assert result["editable_ratio"] is None


def test_classify_rules():
    assert eval_docx_structure.classify({"chars": 0, "textboxes": 0, "body_paragraphs": 0}) == (
        "empty"
    )
    assert (
        eval_docx_structure.classify({"chars": 0, "textboxes": 0, "body_paragraphs": 0}, 3)
        == "raster"
    )
    assert (
        eval_docx_structure.classify({"chars": 5, "textboxes": 0, "body_paragraphs": 2}) == "reflow"
    )
    assert (
        eval_docx_structure.classify({"chars": 5, "textboxes": 3, "body_paragraphs": 0}) == "fixed"
    )
    assert (
        eval_docx_structure.classify({"chars": 5, "textboxes": 3, "body_paragraphs": 2}) == "mixed"
    )
    assert (
        eval_docx_structure.classify(
            {
                "chars": 500,
                "textboxes": 30,
                "body_paragraphs": 1,
                "textbox_paragraphs": 999,
            }
        )
        == "fixed"
    )
    assert (
        eval_docx_structure.classify(
            {
                "chars": 500,
                "textboxes": 30,
                "body_paragraphs": 50,
                "textbox_paragraphs": 50,
            }
        )
        == "mixed"
    )


def test_summarize_aggregates_samples():
    samples = {
        "a.pdf": {
            "status": "ok",
            "kind": "reflow",
            "editable_ratio": 1.0,
            "tables": 2,
            "textboxes": 0,
            "heading_paragraphs": 1,
            "list_items": 0,
            "omml": 0,
        },
        "b.pdf": {
            "status": "ok",
            "kind": "mixed",
            "editable_ratio": 0.5,
            "tables": 0,
            "textboxes": 4,
            "heading_paragraphs": 0,
            "list_items": 3,
            "omml": 1,
        },
        "c.pdf": {"status": "error", "error": "超时"},
    }

    summary = eval_docx_structure.summarize(samples)

    assert summary["documents"] == 3
    assert summary["ok"] == 2
    assert summary["failed"] == 1
    assert summary["kinds"] == {
        "reflow": 1,
        "mixed": 1,
        "fixed": 0,
        "raster": 0,
        "empty": 0,
    }
    assert summary["editable_document_rate"] == 0.5
    assert summary["mean_editable_ratio"] == 0.75
    assert summary["tables"] == 2
    assert summary["textboxes"] == 4
    assert summary["list_items"] == 3
    assert summary["omml"] == 1


def test_render_markdown_lists_every_sample():
    payload = {
        "layout": "auto",
        "max_pages": 20,
        "summary": eval_docx_structure.summarize(
            {
                "a.pdf": {
                    "status": "ok",
                    "kind": "fixed",
                    "editable_ratio": 0.0,
                    "body_paragraphs": 0,
                    "textbox_paragraphs": 9,
                    "tables": 0,
                    "heading_paragraphs": 0,
                    "list_items": 0,
                    "seconds": 1.5,
                },
                "b.pdf": {"status": "error", "error": "超时"},
            }
        ),
        "samples": {
            "a.pdf": {
                "status": "ok",
                "kind": "fixed",
                "editable_ratio": 0.0,
                "body_paragraphs": 0,
                "textbox_paragraphs": 9,
                "tables": 0,
                "heading_paragraphs": 0,
                "list_items": 0,
                "seconds": 1.5,
            },
            "b.pdf": {"status": "error", "error": "超时"},
        },
    }

    markdown = eval_docx_structure.render_markdown(payload)

    assert "| a.pdf | ok | 保留原版式 | 0.0000 | 0 | 9 | 0 | 0 | 0 | 1.5s |" in markdown
    assert "| b.pdf | 失败 | — | — | — | — | — | — | — | — |" in markdown
    assert "每份取前 20 页" in markdown
