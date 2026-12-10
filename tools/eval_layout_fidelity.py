"""排版保真评测：把「排版不跑」从主观标注变成可测指标。

DOCX 是流式文档，没有绝对坐标，故用三个可精确校验的代理指标：
1. 表格网格结构：行列数 + 单元格矩阵与源 PDF 完全一致
2. 阅读顺序：源 PDF 按坐标排序的文本行序列 == DOCX 文本段落序列
3. 图片相对位置：源 PDF 与图片垂直重叠的文字，在 DOCX 中应紧邻图片（环绕关系代理）

用法：py -3.12 -m tools.eval_layout_fidelity
"""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

import pymupdf
from docx import Document

from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.factory import build_converter_registry
from tests.fixtures.eval_samples import (
    make_floating_image_pdf,
    make_table_pdf,
    make_two_column_pdf,
)


def convert(source: Path, target: Path) -> None:
    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))
    build_converter_registry().resolve(key).convert(ConversionContext(key, source, target))


def pdf_text_lines(path: Path) -> list[str]:
    document = pymupdf.open(str(path))
    try:
        lines: list[tuple[float, float, str]] = []
        for page in document:
            for block in page.get_text("dict")["blocks"]:
                for line in block.get("lines", []):
                    text = "".join(span["text"] for span in line["spans"]).strip()
                    if text:
                        lines.append((round(line["bbox"][1]), round(line["bbox"][0]), text))
        return [text for _, _, text in sorted(lines)]
    finally:
        document.close()


def docx_text_lines(path: Path) -> list[str]:
    document = Document(str(path))
    lines = [paragraph.text.strip() for paragraph in document.paragraphs if paragraph.text.strip()]
    for table in document.tables:
        for row in table.rows:
            lines.extend(cell.text.strip() for cell in row.cells if cell.text.strip())
    return lines


def table_grids(path: Path) -> list[list[list[str]]]:
    document = Document(str(path))
    return [
        [[cell.text.strip() for cell in row.cells] for row in table.rows]
        for table in document.tables
    ]


def check(name: str, passed: bool, **extra) -> dict:
    return {"scenario": name, "status": "ok" if passed else "fail", **extra}


def run(workdir: Path) -> list[dict]:
    results: list[dict] = []

    # 1. 表格网格结构：行列 + 单元格矩阵精确一致
    table_pdf = workdir / "table.pdf"
    expected_table = make_table_pdf(table_pdf)
    table_docx = workdir / "table.docx"
    convert(table_pdf, table_docx)
    grids = table_grids(table_docx)
    results.append(
        check(
            "table_grid_structure",
            len(grids) == 1
            and len(grids[0]) == len(expected_table)
            and all(len(row) == len(expected_table[index]) for index, row in enumerate(grids[0]))
            and grids[0] == [list(row) for row in expected_table],
            expected=expected_table,
            actual=grids,
        )
    )

    # 2. 阅读顺序：双栏 PDF 的栏级顺序 == DOCX 段落顺序
    columns_pdf = workdir / "columns.pdf"
    column_paragraphs = make_two_column_pdf(columns_pdf)
    columns_docx = workdir / "columns.docx"
    convert(columns_pdf, columns_docx)
    actual_order = docx_text_lines(columns_docx)
    expected_order = list(column_paragraphs)
    results.append(
        check(
            "reading_order_two_column",
            actual_order == expected_order,
            expected=expected_order,
            actual=actual_order,
        )
    )

    # 3. 图片相对位置：与图片垂直重叠的文字在 DOCX 中应紧邻图片（±1 段）
    float_pdf = workdir / "float.pdf"
    info = make_floating_image_pdf(float_pdf)
    rect = info["image_rect"]  # type: ignore[index]
    float_docx = workdir / "float.docx"
    convert(float_pdf, float_docx)
    document = Document(str(float_docx))
    paragraphs = [paragraph.text.strip() for paragraph in document.paragraphs]
    image_index = next(
        (
            index
            for index, paragraph in enumerate(document.paragraphs)
            if paragraph._element.xpath(".//w:drawing")
        ),
        None,
    )
    # 源 PDF 中与图片垂直重叠的行
    source_doc = pymupdf.open(str(float_pdf))
    try:
        overlapping = [
            line["spans"][0]["text"].strip()
            for block in source_doc[0].get_text("dict")["blocks"]
            for line in block.get("lines", [])
            if line["spans"] and not (line["bbox"][3] < rect[1] or line["bbox"][1] > rect[3])
        ]
    finally:
        source_doc.close()
    nearby_text_indices = [index for index, text in enumerate(paragraphs) if text in overlapping]
    proximity_ok = image_index is not None and any(
        abs(index - image_index) <= 1 for index in nearby_text_indices
    )
    results.append(
        check(
            "image_relative_position",
            proximity_ok,
            image_paragraph=image_index,
            nearby_text_paragraphs=nearby_text_indices,
            source_overlapping=overlapping,
            docx_paragraphs=paragraphs,
        )
    )

    # 4. 行间公式定位：源 PDF 的公式行在 DOCX 中成为可编辑 OMML
    formula_pdf = workdir / "formula.pdf"
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 100), "Introduction to the equation below", fontsize=11)
    page.insert_text((72, 160), "E = mc^2 ± 2 / x_i = y_1 ± 3", fontsize=13)
    page.insert_text((72, 220), "Conclusion follows from this", fontsize=11)
    document.save(str(formula_pdf))
    document.close()
    formula_docx = workdir / "formula.docx"
    convert(formula_pdf, formula_docx)
    formula_doc = Document(str(formula_docx))
    omml_count = len(
        formula_doc.element.body.findall(
            ".//{http://schemas.openxmlformats.org/officeDocument/2006/math}oMath"
        )
    )
    ordinary_text = [p.text.strip() for p in formula_doc.paragraphs if p.text.strip()]
    results.append(
        check(
            "formula_position",
            omml_count == 1
            and any("Introduction" in text for text in ordinary_text)
            and any("Conclusion" in text for text in ordinary_text),
            omml_count=omml_count,
            paragraphs=ordinary_text,
        )
    )

    return results


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    if args.output is not None:
        workdir = Path("eval_layout_out")
        workdir.mkdir(exist_ok=True)
        results = run(workdir)
    else:
        with tempfile.TemporaryDirectory(prefix="eval-layout-") as temp:
            results = run(Path(temp))

    passed = sum(row["status"] == "ok" for row in results)
    payload = {
        "tool": "eval_layout_fidelity",
        "standard": "100% — 表格网格/阅读顺序/图片相对位置精确一致",
        "summary": {"total": len(results), "passed": passed},
        "scenarios": results,
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    print(text)
    if args.output is not None:
        args.output.write_text(text + "\n", encoding="utf-8")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
