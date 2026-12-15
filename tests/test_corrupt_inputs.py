"""损坏/空/缺失输入的错误契约：转换必须抛中文 ConversionError，不泄露服务器路径。"""

from __future__ import annotations

import io

import pytest
from PIL import Image

from convert_tool.domain.exceptions import ConversionError, TaskCancelledError
from convert_tool.domain.value_objects import ConversionKey, FileFormat
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.factory import build_converter_registry
from convert_tool.infrastructure.converters.input_guard import guard_image, guard_pdf

GARBAGE = b"this is not a real document at all\x00\x01"


def _convert(registry, source_format: str, target_format: str, source, target):
    key = ConversionKey(FileFormat(source_format), FileFormat(target_format))
    registry.resolve(key).convert(
        ConversionContext(key=key, source_path=source, target_path=target)
    )


@pytest.mark.parametrize("payload", [b"", GARBAGE], ids=["empty", "garbage"])
@pytest.mark.parametrize(
    ("source_format", "target_format"),
    [("png", "pdf"), ("png", "jpg"), ("jpg", "png"), ("webp", "pdf"), ("tiff", "bmp")],
)
def test_bad_image_inputs_raise_friendly_conversion_error(
    tmp_path, payload, source_format, target_format
):
    registry = build_converter_registry()
    source = tmp_path / f"bad.{source_format}"
    source.write_bytes(payload)
    target = tmp_path / f"out.{target_format}"

    with pytest.raises(ConversionError) as caught:
        _convert(registry, source_format, target_format, source, target)

    message = str(caught.value)
    assert message.startswith("无法读取图片「bad.")
    assert str(tmp_path) not in message


@pytest.mark.parametrize("payload", [b"", GARBAGE], ids=["empty", "garbage"])
@pytest.mark.parametrize(
    "target_format",
    ["png", "jpg", "tiff", "jp2", "txt", "md", "html", "xml", "rtf", "xlsx", "pptx"],
)
def test_bad_pdf_inputs_raise_friendly_conversion_error(tmp_path, payload, target_format):
    registry = build_converter_registry()
    source = tmp_path / "bad.pdf"
    source.write_bytes(payload)
    target = tmp_path / f"out.{target_format}"

    with pytest.raises(ConversionError) as caught:
        _convert(registry, "pdf", target_format, source, target)

    message = str(caught.value)
    assert "bad.pdf" in message
    assert "无法打开 PDF" in message or "PDF 文件为空" in message
    assert str(tmp_path) not in message


@pytest.mark.parametrize("payload", [b"", GARBAGE], ids=["empty", "garbage"])
@pytest.mark.parametrize("target_format", ["txt", "md", "html"])
def test_bad_docx_inputs_raise_friendly_conversion_error(tmp_path, payload, target_format):
    registry = build_converter_registry()
    source = tmp_path / "bad.docx"
    source.write_bytes(payload)
    target = tmp_path / f"out.{target_format}"

    with pytest.raises(ConversionError) as caught:
        _convert(registry, "docx", target_format, source, target)

    message = str(caught.value)
    assert "bad.docx" in message
    assert "Word 文件为空" in message or "无法读取 Word 文档" in message
    assert str(tmp_path) not in message


@pytest.mark.parametrize("payload", [b"", GARBAGE], ids=["empty", "garbage"])
@pytest.mark.parametrize("target_format", ["csv", "json", "html", "xml"])
def test_bad_xlsx_inputs_raise_friendly_conversion_error(tmp_path, payload, target_format):
    registry = build_converter_registry()
    source = tmp_path / "bad.xlsx"
    source.write_bytes(payload)
    target = tmp_path / f"out.{target_format}"

    with pytest.raises(ConversionError) as caught:
        _convert(registry, "xlsx", target_format, source, target)

    message = str(caught.value)
    assert "bad.xlsx" in message
    assert "Excel 文件为空" in message or "无法读取 Excel 表格" in message
    assert str(tmp_path) not in message


@pytest.mark.parametrize("payload", [b"", GARBAGE], ids=["empty", "garbage"])
@pytest.mark.parametrize(
    ("source_format", "target_format"),
    [
        ("docx", "pdf"),
        ("xlsx", "pdf"),
        ("pptx", "pdf"),
        ("docx", "png"),
        ("xlsx", "png"),
        ("pptx", "png"),
    ],
)
def test_bad_ooxml_office_exports_fail_before_com(tmp_path, payload, source_format, target_format):
    registry = build_converter_registry()
    source = tmp_path / f"bad.{source_format}"
    source.write_bytes(payload)
    target = tmp_path / f"out.{target_format}"

    with pytest.raises(ConversionError) as caught:
        _convert(registry, source_format, target_format, source, target)

    message = str(caught.value)
    assert f"bad.{source_format}" in message
    assert "文件为空" in message or "无法读取" in message
    assert str(tmp_path) not in message


def test_csv_control_chars_are_stripped_before_writing_xlsx(tmp_path):
    from openpyxl import load_workbook

    source = tmp_path / "ctrl.csv"
    source.write_text("name,note\nA,hello\x00\x01world\n", encoding="utf-8")
    target = tmp_path / "out.xlsx"
    _convert(build_converter_registry(), "csv", "xlsx", source, target)

    workbook = load_workbook(target)
    try:
        assert workbook.active["A2"].value == "A"
        assert workbook.active["B2"].value == "helloworld"
    finally:
        workbook.close()


def test_json_control_chars_are_stripped_before_writing_xlsx(tmp_path):
    from openpyxl import load_workbook

    source = tmp_path / "ctrl.json"
    source.write_text('{"name": "a\\u0000b\\u0001c"}', encoding="utf-8")
    target = tmp_path / "out.xlsx"
    _convert(build_converter_registry(), "json", "xlsx", source, target)

    workbook = load_workbook(target)
    try:
        assert workbook.active.cell(row=2, column=2).value == "abc"
    finally:
        workbook.close()


def test_runner_reports_missing_source_without_server_path(tmp_path):
    from convert_tool.domain.entities import ConversionTask
    from convert_tool.infrastructure.converters.engine import LocalConversionRunner
    from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
    from tests.conftest import NOW

    storage = LocalFileStorage(tmp_path)
    source = storage.store_upload("report.txt", io.BytesIO(b"hello"))
    task = ConversionTask.create("t-missing", source, FileFormat("pdf"), NOW)
    storage.path_of(source).unlink()

    with pytest.raises(ConversionError, match="源文件不存在或已被删除：report.txt") as caught:
        LocalConversionRunner(storage, build_converter_registry()).run(task)

    assert str(tmp_path) not in str(caught.value)


def test_guards_preserve_cancellation_signal(tmp_path):
    class _Converter:
        @guard_image
        def image(self, context):
            raise TaskCancelledError("取消")

        @guard_pdf
        def pdf(self, context):
            raise TaskCancelledError("取消")

    context = ConversionContext(
        key=ConversionKey(FileFormat("png"), FileFormat("pdf")),
        source_path=tmp_path / "a.png",
        target_path=tmp_path / "a.pdf",
    )
    converter = _Converter()
    with pytest.raises(TaskCancelledError):
        converter.image(context)
    with pytest.raises(TaskCancelledError):
        converter.pdf(context)


def test_truncated_png_embedding_raises_friendly_conversion_error(tmp_path):
    buffer = io.BytesIO()
    Image.new("RGB", (160, 100), "white").save(buffer, "PNG")
    payload = buffer.getvalue()
    source = tmp_path / "truncated.png"
    source.write_bytes(payload[: len(payload) // 2])
    registry = build_converter_registry()
    target = tmp_path / "out.pdf"

    with pytest.raises(ConversionError, match="无法读取图片「truncated.png」"):
        _convert(registry, "png", "pdf", source, target)
    assert not target.exists()


def test_guards_do_not_mask_programming_errors(tmp_path):
    class _Converter:
        @guard_image
        def image(self, context):
            raise KeyError("bug")

        @guard_pdf
        def pdf(self, context):
            raise AttributeError("bug")

    context = ConversionContext(
        key=ConversionKey(FileFormat("png"), FileFormat("pdf")),
        source_path=tmp_path / "a.png",
        target_path=tmp_path / "a.pdf",
    )
    converter = _Converter()
    with pytest.raises(KeyError):
        converter.image(context)
    with pytest.raises(AttributeError):
        converter.pdf(context)


def test_image_guard_reports_missing_file(tmp_path):
    class _Converter:
        @guard_image
        def convert(self, context):
            raise FileNotFoundError(context.source_path)

    context = ConversionContext(
        key=ConversionKey(FileFormat("png"), FileFormat("pdf")),
        source_path=tmp_path / "missing.png",
        target_path=tmp_path / "out.pdf",
    )
    with pytest.raises(ConversionError, match="图片文件不存在：missing.png"):
        _Converter().convert(context)
