"""全能力格式矩阵工具的单元测试：真值抽取口径、输出校验、结构断言与基线产物一致性。"""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pymupdf
import pytest
from PIL import Image

from tools import eval_format_matrix as matrix


def _png(size=(20, 20), color="white") -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, format="PNG")
    return buffer.getvalue()


def test_strip_rtf_decodes_gbk_bytes_and_drops_font_table():
    raw = (
        r"{\rtf1\ansi\ansicpg936{\fonttbl{\f0\fnil\fcharset134 SimSun;}}"
        r"\f0 \'b2\'e2\'ca\'d4 \u25968?}"
    )

    text = matrix._strip_rtf(raw)

    assert "测试" in text
    assert "数" in text
    assert "SimSun" not in text


def test_markdown_text_drops_syntax_link_urls_and_fence_language():
    source = "# 标题\n\n[链接](https://example.com/a)\n```python\ncode\n```\n"

    assert matrix._markdown_text(source) == "标题链接code"


def test_extract_text_docx_reads_body_only(tmp_path):
    source = tmp_path / "a.docx"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body><w:p><w:r><w:t>正文内容</w:t></w:r></w:p></w:body></w:document>",
        )
        archive.writestr(
            "word/header1.xml",
            '<w:hdr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:p><w:r><w:t>页眉内容</w:t></w:r></w:p></w:hdr>",
        )

    text = matrix.extract_text(source)

    assert text is not None and "正文内容" in text
    assert "页眉内容" not in text


def test_extract_text_csv_and_html_and_epub(tmp_path):
    csv_path = tmp_path / "a.csv"
    csv_path.write_text("姓名,部门\n张三,研发部\n", encoding="utf-8")
    assert matrix.extract_text(csv_path) == "姓名\n部门\n张三\n研发部"

    html_path = tmp_path / "a.html"
    html_path.write_text(
        "<html><head><title>标签页标题</title></head><body><p>可见正文</p>"
        "<div style='display:none'>隐藏块</div></body></html>",
        encoding="utf-8",
    )
    html_text = matrix.extract_text(html_path)
    assert html_text is not None and "可见正文" in html_text
    assert "标签页标题" not in html_text and "隐藏块" not in html_text

    epub_path = tmp_path / "a.epub"
    chapter = (
        '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>第一章</title></head>'
        "<body><nav>目录导航</nav><h1>第一章 概览</h1><p>正文段落</p></body></html>"
    )
    with zipfile.ZipFile(epub_path, "w") as archive:
        archive.writestr("OEBPS/nav.xhtml", "<html><body>目录导航</body></html>")
        archive.writestr("OEBPS/toc.xhtml", "<html><body>目录</body></html>")
        archive.writestr("OEBPS/chapter1.xhtml", chapter)
    epub_text = matrix.extract_text(epub_path)
    assert epub_text is not None
    assert epub_text.count("第一章") == 1
    assert "概览" in epub_text and "正文段落" in epub_text
    assert "目录导航" not in epub_text


def test_validate_reports_image_pdf_csv_and_zip(tmp_path):
    png = tmp_path / "a.png"
    png.write_bytes(_png())
    assert matrix.validate(png)[0] is True

    archive = tmp_path / "images.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("page_1.png", _png())
        bundle.writestr("page_2.png", _png())
    ok, detail = matrix.validate(archive)
    assert ok is True and "2 张图片" in detail

    empty = tmp_path / "empty.txt"
    empty.write_text("", encoding="utf-8")
    assert matrix.validate(empty)[0] is False

    csv_path = tmp_path / "a.csv"
    csv_path.write_text("a,b\n1,2\n", encoding="utf-8")
    assert matrix.validate(csv_path)[0] is True

    bad_json = tmp_path / "bad.json"
    bad_json.write_text("{", encoding="utf-8")
    assert matrix.validate(bad_json)[0] is False

    rtf = tmp_path / "a.rtf"
    rtf.write_text("{\\rtf1 hello}", encoding="latin-1")
    assert matrix.validate(rtf)[0] is True


def test_structural_error_checks_page_and_frame_counts(tmp_path):
    pdf = tmp_path / "two.pdf"
    document = pymupdf.open()
    document.new_page()
    document.new_page()
    document.save(str(pdf))
    document.close()

    single = tmp_path / "one.png"
    single.write_bytes(_png())
    error = matrix._structural_error("pdf", "png", pdf, single)
    assert error is not None and "2 页" in error

    two_pages = tmp_path / "two.zip"
    with zipfile.ZipFile(two_pages, "w") as bundle:
        bundle.writestr("page_1.png", _png())
        bundle.writestr("page_2.png", _png())
    assert matrix._structural_error("pdf", "png", pdf, two_pages) is None

    one_page_pdf = tmp_path / "one.pdf"
    document = pymupdf.open()
    document.new_page()
    document.save(str(one_page_pdf))
    document.close()
    assert matrix._structural_error("png", "pdf", single, one_page_pdf) is None
    two_page_pdf = tmp_path / "two_out.pdf"
    two_page_pdf.write_bytes(pdf.read_bytes())
    assert matrix._structural_error("png", "pdf", single, two_page_pdf) is not None


def test_structural_error_rejects_one_cell_table(tmp_path):
    from openpyxl import Workbook

    workbook = Workbook()
    workbook.active["A1"] = "只有一格"
    tiny = tmp_path / "tiny.xlsx"
    workbook.save(tiny)
    sample = tmp_path / "格式-合成-表格截图.png"
    sample.write_bytes(_png())

    error = matrix._structural_error("png", "xlsx", sample, tiny)
    assert error is not None and "1 行" in error

    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["序号", "项目"])
    sheet.append(["1", "格式矩阵"])
    table = tmp_path / "table.xlsx"
    workbook.save(table)
    assert matrix._structural_error("png", "xlsx", sample, table) is None
    # 非「表格截图」的图片走通用校验，不做表格尺寸断言
    assert matrix._structural_error("png", "xlsx", tmp_path / "photo.png", tiny) is None


def test_baseline_artifact_is_consistent_and_has_no_failures():
    root = Path(__file__).resolve().parents[1]
    payload = json.loads(
        (root / "docs" / "baselines" / "format_matrix.json").read_text(encoding="utf-8")
    )
    summary = payload["summary"]
    rows = payload["rows"]

    assert summary["pairs"] == len(rows) == 96
    counts = {"pass": 0, "warn": 0, "fail": 0, "no_sample": 0}
    for row in rows:
        counts[row["status"]] += 1
        assert row["samples"], f"{row['pair']} 没有样本"
    for status, count in counts.items():
        assert summary[status] == count
    assert counts["fail"] == 0
    assert counts["no_sample"] == 0
    assert summary.get("recall_min", 0) >= 0.9
    markdown = (root / "docs" / "baselines" / "format_matrix.md").read_text(encoding="utf-8")
    assert "96" in markdown and "全能力格式矩阵评测" in markdown


@pytest.mark.parametrize("name", ["format_matrix.json", "format_matrix.md"])
def test_baseline_artifacts_exist(name):
    root = Path(__file__).resolve().parents[1]
    artifact = root / "docs" / "baselines" / name
    assert artifact.is_file() and artifact.stat().st_size > 100
