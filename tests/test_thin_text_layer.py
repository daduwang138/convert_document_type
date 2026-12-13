"""稀薄文本层判定：整页照片 + 零星几个字必须按扫描件走 OCR。

真实触发样本：政务公开的证件样张（`公开-居民身份证样证.pdf`、`公开-护照样图.pdf`、
`公开-机动车行驶证样本.pdf`）。它们带 3–13 个字的文本层，改之前会走坐标重建，
Word 里只剩那几个字和原图，证件正文完全没被识别。
"""

from __future__ import annotations

import io
import zipfile

import pytest

from convert_tool.domain.value_objects import (
    ConversionKey,
    Document,
    FileFormat,
    OcrLine,
    OcrPage,
)
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.factory import build_converter_registry
from convert_tool.infrastructure.converters.scanned_pdf import (
    OcrEditableDocxFallback,
    OcrTextFallback,
)
from convert_tool.infrastructure.converters.text_layer import (
    MAX_PRIVATE_USE_RATIO,
    has_usable_text_layer,
    informative_chars,
    is_garbled_text,
    private_use_ratio,
)
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage


class StubOcr:
    def __init__(self, storage: LocalFileStorage) -> None:
        self._storage = storage
        self.calls = 0

    @property
    def status(self):
        from convert_tool.domain.value_objects import OcrStatus

        return OcrStatus("stub", True, "")

    def recognize(self, document: Document) -> tuple[OcrPage, ...]:
        self.calls += 1
        return (
            OcrPage(
                page=1,
                lines=("证件正文",),
                boxes=(OcrLine("证件正文", confidence=1.0),),
            ),
        )


def _photo_pdf(path, text: str | None = None, *, coverage: float = 0.55) -> None:
    """造一页「照片为主 + 可选零星文字」的 PDF。"""
    import pymupdf
    from PIL import Image

    document = pymupdf.open()
    page = document.new_page()  # 595 × 842
    width = page.rect.width * coverage
    height = page.rect.height * coverage
    image = Image.new("RGB", (int(width), int(height)), (200, 210, 220))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    page.insert_image(pymupdf.Rect(20, 20, 20 + width, 20 + height), stream=buffer.getvalue())
    if text:
        page.insert_text((72, 40), text)
    document.save(path)
    document.close()


def _text_pdf(path, text: str) -> None:
    import pymupdf

    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), text)
    document.save(path)
    document.close()


def _docx_text(path) -> list[str]:
    import re

    xml = zipfile.ZipFile(path).read("word/document.xml").decode("utf-8")
    return re.findall(r"<w:t[^>]*>([^<]*)</w:t>", xml)


def test_informative_chars_ignores_whitespace():
    assert informative_chars(" 样 图：\n\n 1 ") == 4


def test_photo_page_with_a_few_chars_is_scanned(tmp_path):
    pdf = tmp_path / "specimen.pdf"
    _photo_pdf(pdf, "样图：")
    assert has_usable_text_layer(pdf) is False


def test_photo_page_without_text_is_scanned(tmp_path):
    pdf = tmp_path / "scan.pdf"
    _photo_pdf(pdf, None)
    assert has_usable_text_layer(pdf) is False


def test_blank_vector_form_stays_text_layer(tmp_path):
    """有表格线、只有标题、没有大图的空白表单，不能被 OCR 把表格结构冲掉。"""
    import pymupdf

    pdf = tmp_path / "form.pdf"
    document = pymupdf.open()
    page = document.new_page()
    for offset in range(6):
        y = 120 + offset * 60
        page.draw_line((60, y), (535, y))
    page.insert_text((72, 90), "门诊病历首页")
    document.save(pdf)
    document.close()
    assert has_usable_text_layer(pdf) is True


def test_normal_text_page_is_text_layer(tmp_path):
    pdf = tmp_path / "text.pdf"
    _text_pdf(pdf, "这是一段正常正文" * 20)
    assert has_usable_text_layer(pdf) is True


def test_garbled_private_use_text_layer_is_garbled():
    """字体缺 ToUnicode 的 PDF 抽出来是私用区字符，必须判乱码改走 OCR。

    合成 PDF 时 pymupdf 会把私用区字形替换成「·」，造不出真实乱码，
    因此直接测判定函数；真实样本（WS/T 500 系列）私用区占比 3.9%–5.3%。
    """
    garbled = ("".join(chr(0xE000 + index % 200) for index in range(40)) + "表格") * 10
    assert is_garbled_text(garbled) is True
    assert private_use_ratio(garbled) > MAX_PRIVATE_USE_RATIO
    assert is_garbled_text("患者姓名 性别 年龄 入院日期" * 40) is False
    # 少量私用区（正文里夹几个符号）不算乱码
    occasional = ("正常中文正文" * 50) + "".join(chr(0xE000 + index) for index in range(5))
    assert is_garbled_text(occasional) is False


def test_thin_text_layer_docx_falls_back_to_ocr(tmp_path):
    storage = LocalFileStorage(tmp_path)
    ocr = StubOcr(storage)
    pdf = tmp_path / "specimen.pdf"
    _photo_pdf(pdf, "样图：")
    out = tmp_path / "out.docx"
    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))

    registry = build_converter_registry(scanned_fallback=OcrEditableDocxFallback(ocr, storage))
    registry.resolve(key).convert(ConversionContext(key, pdf, out))

    assert ocr.calls == 1
    assert "证件正文" in "".join(_docx_text(out))


def test_thin_text_layer_text_target_uses_ocr(tmp_path):
    storage = LocalFileStorage(tmp_path)
    ocr = StubOcr(storage)
    pdf = tmp_path / "specimen.pdf"
    _photo_pdf(pdf, "样图：")
    out = tmp_path / "out.txt"
    key = ConversionKey(FileFormat("pdf"), FileFormat("txt"))

    registry = build_converter_registry(scanned_text_fallback=OcrTextFallback(ocr, storage))
    registry.resolve(key).convert(ConversionContext(key, pdf, out))

    assert ocr.calls == 1
    assert "证件正文" in out.read_text(encoding="utf-8")


def test_thin_text_layer_without_fallback_raises(tmp_path):
    pdf = tmp_path / "specimen.pdf"
    _photo_pdf(pdf, "样图：")
    out = tmp_path / "out.docx"
    key = ConversionKey(FileFormat("pdf"), FileFormat("docx"))

    with pytest.raises(Exception, match="扫描件"):
        build_converter_registry().resolve(key).convert(ConversionContext(key, pdf, out))
