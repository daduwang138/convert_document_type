from __future__ import annotations

import json
from pathlib import Path

import pytest

from convert_tool.domain.exceptions import UnsupportedConversionError
from convert_tool.domain.value_objects import ConversionKey, FileFormat, Quality
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.factory import build_converter_registry
from convert_tool.infrastructure.converters.image import ImageToPdfConverter
from convert_tool.infrastructure.converters.pdf import (
    PdfToImageConverter,
    PdfToTextConverter,
)
from convert_tool.infrastructure.converters.registry import (
    ConversionRegistration,
    ConverterRegistry,
)
from convert_tool.infrastructure.converters.spreadsheet import (
    CsvToXlsxConverter,
    SpreadsheetToCsvConverter,
    SpreadsheetToJsonConverter,
)
from convert_tool.infrastructure.converters.text import (
    DocxToTextConverter,
    TextToDocxConverter,
)


def context(source: Path, source_format: str, target: Path, target_format: str):
    return ConversionContext(
        key=ConversionKey(FileFormat(source_format), FileFormat(target_format)),
        source_path=source,
        target_path=target,
    )


def test_text_to_docx_and_back(tmp_path):
    pytest.importorskip("docx")
    source = tmp_path / "note.txt"
    source.write_text("你好，世界\n第二行", encoding="utf-8")
    docx = tmp_path / "note.docx"
    TextToDocxConverter().convert(context(source, "txt", docx, "docx"))
    assert docx.read_bytes()[:2] == b"PK"

    text = tmp_path / "note-out.txt"
    DocxToTextConverter().convert(context(docx, "docx", text, "txt"))
    assert "你好，世界" in text.read_text(encoding="utf-8")


def test_image_to_pdf(tmp_path):
    pytest.importorskip("PIL")
    from PIL import Image

    image = tmp_path / "a.png"
    Image.new("RGB", (40, 30), "white").save(image)
    pdf = tmp_path / "a.pdf"
    ImageToPdfConverter().convert(context(image, "png", pdf, "pdf"))
    assert pdf.read_bytes().startswith(b"%PDF")


@pytest.fixture
def sample_pdf(tmp_path):
    from convert_tool.infrastructure.converters.pdf import _pymupdf

    try:
        pymupdf = _pymupdf()
    except ImportError:
        pytest.skip("PyMuPDF 未安装")
    path = tmp_path / "sample.pdf"
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), "hello world")
    document.save(path)
    document.close()
    return path


def test_pdf_to_text(tmp_path, sample_pdf):
    target = tmp_path / "sample.txt"
    PdfToTextConverter().convert(context(sample_pdf, "pdf", target, "txt"))
    assert "hello world" in target.read_text(encoding="utf-8")


def test_pdf_to_png_and_tiff(tmp_path, sample_pdf):
    pytest.importorskip("PIL")
    png = tmp_path / "sample.png"
    PdfToImageConverter().convert(context(sample_pdf, "pdf", png, "png"))
    assert png.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")

    tiff = tmp_path / "sample.tiff"
    PdfToImageConverter().convert(context(sample_pdf, "pdf", tiff, "tiff"))
    assert tiff.read_bytes()[:2] in (b"II", b"MM")


def _make_multi_page_pdf(path, pages: int) -> None:
    from convert_tool.infrastructure.converters.pdf import _pymupdf

    document = _pymupdf().open()
    for index in range(pages):
        page = document.new_page()
        page.insert_text((72, 72), f"page {index + 1}")
    document.save(path)
    document.close()


def test_pdf_all_pages_to_png_zip(tmp_path):
    import zipfile

    pdf = tmp_path / "multi.pdf"
    _make_multi_page_pdf(pdf, 3)
    archive_path = tmp_path / "pages.png"

    actual = PdfToImageConverter().convert(context(pdf, "pdf", archive_path, "png"))
    assert actual == ".zip"  # 多页 PNG 自动打包

    with zipfile.ZipFile(archive_path) as archive:
        names = archive.namelist()
        assert len(names) == 3
        assert names == [f"page_{i:03d}.png" for i in range(1, 4)]
        assert all(archive.read(name).startswith(b"\x89PNG\r\n\x1a\n") for name in names)


def test_pdf_single_page_png_returns_png(tmp_path):
    single = tmp_path / "single.pdf"
    _make_multi_page_pdf(single, 1)

    out = tmp_path / "out.png"
    actual = PdfToImageConverter().convert(context(single, "pdf", out, "png"))

    assert actual is None  # 单页仍是纯 PNG
    assert out.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")


def test_pdf_single_page_jpeg_and_jpeg2000(tmp_path):
    """PDF→JPEG / JPEG 2000：单页各得一张图，格式必须能被 Pillow 识别。"""
    from PIL import Image

    single = tmp_path / "one.pdf"
    _make_multi_page_pdf(single, 1)

    jpeg = tmp_path / "out.jpg"
    assert PdfToImageConverter().convert(context(single, "pdf", jpeg, "jpg")) is None
    assert Image.open(jpeg).format == "JPEG"

    jp2 = tmp_path / "out.jp2"
    assert PdfToImageConverter().convert(context(single, "pdf", jp2, "jp2")) is None
    assert Image.open(jp2).format == "JPEG2000"


def test_pdf_multi_page_jpeg_jp2_pack_zip_with_own_extension(tmp_path):
    """多页 JPEG / JPEG 2000 打包 ZIP，包内后缀与目标格式一致。"""
    import zipfile

    pdf = tmp_path / "multi.pdf"
    _make_multi_page_pdf(pdf, 2)

    for target in ("jpg", "jp2"):
        archive_path = tmp_path / f"pages.{target}"
        actual = PdfToImageConverter().convert(context(pdf, "pdf", archive_path, target))
        assert actual == ".zip"
        with zipfile.ZipFile(archive_path) as archive:
            names = archive.namelist()
        assert names == [f"page_001.{target}", f"page_002.{target}"]


def test_jpeg_and_jp2_aliases_resolve():
    from convert_tool.domain.value_objects import FileFormat

    assert FileFormat("jpeg").value == "jpg"
    assert FileFormat("JPEG2000").value == "jp2"
    assert FileFormat("j2k").value == "jp2"


def test_runner_renames_multi_page_png_result_to_zip(tmp_path):
    import io
    import zipfile

    from convert_tool.domain.entities import ConversionTask
    from convert_tool.domain.value_objects import FileFormat
    from convert_tool.infrastructure.converters.engine import LocalConversionRunner
    from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
    from tests.conftest import NOW
    from tests.fixtures.in_memory_task_repository import InMemoryTaskRepository

    storage = LocalFileStorage(tmp_path)
    tasks = InMemoryTaskRepository()
    registry = build_converter_registry()
    multi = tmp_path / "report.pdf"
    _make_multi_page_pdf(multi, 3)
    with open(multi, "rb") as stream:
        source = storage.store_upload("report.pdf", io.BytesIO(stream.read()))
    task = ConversionTask.create("t1", source, FileFormat("png"), NOW)
    tasks.add(task)

    runner = LocalConversionRunner(storage, registry)
    result = runner.run(tasks.get("t1"))

    assert result.name.endswith(".zip")  # 多页结果自动改为 ZIP 扩展名
    assert result.file_id == "t1"
    assert zipfile.is_zipfile(storage.path_of(result))


def test_spreadsheet_csv_json_roundtrip(tmp_path):
    pytest.importorskip("openpyxl")
    from openpyxl import Workbook

    source = tmp_path / "sheet.xlsx"
    workbook = Workbook()
    workbook.active.append(["name", "qty"])
    workbook.active.append(["apple", 3])
    workbook.save(source)

    csv_path = tmp_path / "sheet.csv"
    SpreadsheetToCsvConverter().convert(context(source, "xlsx", csv_path, "csv"))
    assert "apple" in csv_path.read_text(encoding="utf-8-sig")

    json_path = tmp_path / "sheet.json"
    SpreadsheetToJsonConverter().convert(context(source, "xlsx", json_path, "json"))
    assert json.loads(json_path.read_text(encoding="utf-8"))[0] == ["name", "qty"]

    rebuilt = tmp_path / "rebuilt.xlsx"
    CsvToXlsxConverter().convert(context(csv_path, "csv", rebuilt, "xlsx"))
    assert rebuilt.read_bytes()[:2] == b"PK"


def test_registry_marks_pdf_to_docx_as_best_effort():
    registry = build_converter_registry(libreoffice_path=None)
    capability = registry.find(ConversionKey(FileFormat("pdf"), FileFormat("docx")))
    assert capability is not None
    assert capability.quality is Quality.BEST_EFFORT
    assert len(registry.capabilities()) > 10


def test_unavailable_converter_is_rejected():
    key = ConversionKey(FileFormat("txt"), FileFormat("docx"))
    registry = ConverterRegistry(
        [
            ConversionRegistration(
                key=key,
                converter=TextToDocxConverter(),
                quality=Quality.HIGH,
                label="test",
                available=False,
                reason="缺少测试依赖",
            )
        ]
    )
    assert registry.find(key).available is False
    with pytest.raises(UnsupportedConversionError, match="缺少测试依赖"):
        registry.resolve(key)


def test_spreadsheet_to_html_handles_merged_cells_in_first_row(tmp_path):
    """首行落在合并区时是 MergedCell，没有 column_letter，列宽仍要能算出来。"""
    pytest.importorskip("openpyxl")
    from openpyxl import Workbook

    from convert_tool.infrastructure.converters.spreadsheet_html import (
        SpreadsheetToHtmlConverter,
    )

    source = tmp_path / "merged.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet["A1"] = "合并标题"
    sheet.merge_cells("A1:B1")
    sheet["A2"], sheet["B2"] = "项目", "金额"
    sheet["A3"], sheet["B3"] = "格式矩阵", 96
    sheet.column_dimensions["A"].width = 20
    workbook.save(source)

    target = tmp_path / "merged.html"
    SpreadsheetToHtmlConverter().convert(context(source, "xlsx", target, "html"))

    html = target.read_text(encoding="utf-8")
    assert 'colspan="2"' in html
    assert "合并标题" in html
    assert "格式矩阵" in html


def test_spreadsheet_to_json_exports_every_sheet(tmp_path):
    pytest.importorskip("openpyxl")
    from openpyxl import Workbook

    source = tmp_path / "multi.xlsx"
    workbook = Workbook()
    first = workbook.active
    first.title = "概览"
    first.append(["项目", "数量"])
    first.append(["矩阵", 96])
    second = workbook.create_sheet("明细")
    second.append(["编号", "说明"])
    second.append([1, "第二张表"])
    workbook.save(source)

    target = tmp_path / "multi.json"
    SpreadsheetToJsonConverter().convert(context(source, "xlsx", target, "json"))

    payload = json.loads(target.read_text(encoding="utf-8"))
    assert set(payload) == {"概览", "明细"}
    assert payload["概览"][1] == ["矩阵", 96]
    assert payload["明细"][1] == [1, "第二张表"]


def test_docx_to_text_keeps_header_and_footer(tmp_path):
    pytest.importorskip("docx")
    from docx import Document

    document = Document()
    document.sections[0].header.paragraphs[0].text = "页眉单位名称"
    document.add_paragraph("正文第一段")
    document.sections[0].footer.paragraphs[0].text = "页脚第 1 页"
    source = tmp_path / "header.docx"
    document.save(source)

    target = tmp_path / "header.txt"
    DocxToTextConverter().convert(context(source, "docx", target, "txt"))

    text = target.read_text(encoding="utf-8")
    assert "页眉单位名称" in text
    assert "正文第一段" in text
    assert "页脚第 1 页" in text


def test_docx_header_only_falls_back_to_header_in_markdown_and_html(tmp_path):
    pytest.importorskip("docx")
    from docx import Document

    from convert_tool.infrastructure.converters.docx_markup import (
        DocxToHtmlConverter,
        DocxToMarkdownConverter,
    )

    document = Document()
    document.sections[0].header.paragraphs[0].text = "仅页眉的文档标题"
    source = tmp_path / "header_only.docx"
    document.save(source)

    markdown = tmp_path / "header_only.md"
    DocxToMarkdownConverter().convert(context(source, "docx", markdown, "md"))
    assert "仅页眉的文档标题" in markdown.read_text(encoding="utf-8")

    html = tmp_path / "header_only.html"
    DocxToHtmlConverter().convert(context(source, "docx", html, "html"))
    assert "仅页眉的文档标题" in html.read_text(encoding="utf-8")
