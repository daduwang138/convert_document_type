"""PDF→Markdown、比较、扫描件增强、PDF/A。"""

from __future__ import annotations

import pytest

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.domain.value_objects import ConversionKey, FileFormat, OperationType
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.factory import build_converter_registry
from convert_tool.infrastructure.operations.compare import compare_pdf
from convert_tool.infrastructure.operations.factory import build_operation_registry
from convert_tool.infrastructure.operations.optimize import enhance_scan, pdf_to_pdfa
from convert_tool.infrastructure.operations.params import CompareParams, OptimizeParams

MD_KEY = ConversionKey(FileFormat("pdf"), FileFormat("md"))


def _structured_pdf(path, title: str = "Document Title", body: str = "Body text"):
    import pymupdf

    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 60), title, fontsize=22)
    page.insert_text((72, 100), body, fontsize=11)
    page.insert_text((72, 130), "- first item", fontsize=11)
    page.insert_text((72, 150), "- second item", fontsize=11)
    document.save(path)
    document.close()


def test_pdf_to_markdown_keeps_headings_and_lists(tmp_path):
    pdf = tmp_path / "doc.pdf"
    _structured_pdf(pdf)
    out = tmp_path / "doc.md"

    build_converter_registry().resolve(MD_KEY).convert(ConversionContext(MD_KEY, pdf, out))

    markdown = out.read_text(encoding="utf-8")
    assert markdown.startswith("# Document Title")
    assert "- first item" in markdown
    assert "- second item" in markdown
    # 相邻列表项应合并为紧凑列表，不被空行拆开
    assert "- first item\n- second item" in markdown


def test_pdf_to_markdown_separates_pages(tmp_path):
    import pymupdf

    pdf = tmp_path / "two.pdf"
    document = pymupdf.open()
    for index in range(2):
        page = document.new_page()
        page.insert_text((72, 72), f"page {index + 1} content", fontsize=11)
    document.save(pdf)
    document.close()
    out = tmp_path / "two.md"

    build_converter_registry().resolve(MD_KEY).convert(ConversionContext(MD_KEY, pdf, out))

    assert "---" in out.read_text(encoding="utf-8")


def test_pdf_to_markdown_rejects_scanned(tmp_path):
    import pymupdf

    pdf = tmp_path / "scan.pdf"
    document = pymupdf.open()
    document.new_page()
    document.save(pdf)
    document.close()

    with pytest.raises(Exception, match="没有文本层"):
        build_converter_registry().resolve(MD_KEY).convert(
            ConversionContext(MD_KEY, pdf, tmp_path / "out.md")
        )


def test_compare_pdf_reports_identical_content(tmp_path):
    pdf = tmp_path / "a.pdf"
    _structured_pdf(pdf)
    out = tmp_path / "report.md"

    compare_pdf([pdf, pdf], out, CompareParams.from_mapping({}))

    assert "完全一致" in out.read_text(encoding="utf-8")


def test_compare_pdf_lists_changed_pages(tmp_path):
    left = tmp_path / "left.pdf"
    right = tmp_path / "right.pdf"
    _structured_pdf(left, body="original body")
    _structured_pdf(right, body="modified body")
    out = tmp_path / "report.md"

    compare_pdf([left, right], out, CompareParams.from_mapping({"context_lines": "2"}))

    report = out.read_text(encoding="utf-8")
    assert "有差异的页数：1 / 1" in report
    assert "## 第 1 页" in report
    assert "-original body" in report or "- original body" in report
    assert "+modified body" in report or "+ modified body" in report


def test_compare_pdf_requires_two_files(tmp_path):
    pdf = tmp_path / "a.pdf"
    _structured_pdf(pdf)
    with pytest.raises(InvalidOperationInputError, match="恰好 2 个文件"):
        compare_pdf([pdf], tmp_path / "out.md", CompareParams.from_mapping({}))


def test_enhance_scan_produces_valid_pdf(tmp_path):
    import pymupdf

    pdf = tmp_path / "scan.pdf"
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "scan content", fontsize=14)
    document.save(pdf)
    document.close()
    out = tmp_path / "enhanced.pdf"

    enhance_scan([pdf], out, OptimizeParams.from_mapping({"threshold": "180"}))

    opened = pymupdf.open(out)
    try:
        assert opened.page_count == 1
    finally:
        opened.close()
    assert out.stat().st_size > 0


def test_enhance_scan_keeps_all_pages(tmp_path):
    import pymupdf

    pdf = tmp_path / "scan-multi.pdf"
    document = pymupdf.open()
    for index in range(3):
        page = document.new_page()
        page.insert_text((72, 72), f"page {index + 1}", fontsize=14)
    document.save(pdf)
    document.close()
    out = tmp_path / "enhanced-multi.pdf"

    enhance_scan([pdf], out, OptimizeParams.from_mapping({"mode": "enhance"}))

    opened = pymupdf.open(out)
    try:
        assert opened.page_count == 3
    finally:
        opened.close()


def test_pdfa_without_ghostscript_reports_clear_error(tmp_path):
    from convert_tool.infrastructure.external.ghostscript import GhostscriptRunner

    runner = GhostscriptRunner(configured_path=str(tmp_path / "missing.exe"))
    if runner.available:
        pytest.skip("本机已安装 Ghostscript")
    pdf = tmp_path / "a.pdf"
    _structured_pdf(pdf)

    with pytest.raises(InvalidOperationInputError, match="Ghostscript"):
        pdf_to_pdfa([pdf], tmp_path / "out.pdf", {}, runner)


def test_new_operations_registered():
    registry = build_operation_registry()
    operations = {item.operation for item in registry.capabilities()}
    # 比较/评分、扫描增强、PDF/A 都已并入对应的复合操作
    assert {OperationType.PDF_COMPARE, OperationType.PDF_OPTIMIZE} <= operations


def test_pdf_to_markdown_places_images_in_reading_order(tmp_path):
    pytest.importorskip("PIL")
    import pymupdf
    from PIL import Image

    image_path = tmp_path / "pic.png"
    Image.new("RGB", (40, 30), (0, 180, 0)).save(image_path)
    pdf = tmp_path / "ordered.pdf"
    document = pymupdf.open()
    page = document.new_page(width=595, height=842)
    page.insert_text((72, 72), "First paragraph", fontsize=11)
    page.insert_image(pymupdf.Rect(72, 100, 192, 190), filename=str(image_path))
    page.insert_text((72, 240), "Second paragraph", fontsize=11)
    document.save(pdf)
    document.close()
    out = tmp_path / "ordered.md"

    build_converter_registry().resolve(MD_KEY).convert(ConversionContext(MD_KEY, pdf, out))

    markdown = out.read_text(encoding="utf-8")
    assert "First paragraph" in markdown and "Second paragraph" in markdown
    assert "![PDF 图像](data:image/png;base64," in markdown
    assert markdown.index("First paragraph") < markdown.index("![PDF 图像]")
    assert markdown.index("![PDF 图像]") < markdown.index("Second paragraph")
