"""第一梯队高精度操作：加密、解锁、密文删除、表单填写、精细压缩。"""

from __future__ import annotations

import pytest

from convert_tool.domain.exceptions import InvalidOperationInputError
from convert_tool.infrastructure.operations.factory import build_operation_registry
from convert_tool.infrastructure.operations.optimize import optimize_pdf
from convert_tool.infrastructure.operations.params import (
    CleanupParams,
    OptimizeParams,
    PasswordParams,
)
from convert_tool.infrastructure.operations.security import (
    decrypt_pdf,
    encrypt_pdf,
    fill_pdf_form,
    redact_pdf,
)


def _make_pdf(path, text: str = "hello world"):
    import pymupdf

    document = pymupdf.open()
    page = document.new_page()
    if text:
        page.insert_text((72, 72), text)
    document.save(path)
    document.close()


def test_encrypt_then_decrypt_roundtrip(tmp_path):
    pdf = tmp_path / "in.pdf"
    _make_pdf(pdf)
    encrypted = tmp_path / "enc.pdf"
    decrypted = tmp_path / "dec.pdf"

    encrypt_pdf([pdf], encrypted, PasswordParams.from_mapping({"user_pw": "u1", "owner_pw": "o1"}))
    import pymupdf

    locked = pymupdf.open(encrypted)
    try:
        assert locked.needs_pass
        assert locked.authenticate("wrong") == 0
        assert locked.authenticate("u1") > 0
    finally:
        locked.close()

    decrypt_pdf([encrypted], decrypted, PasswordParams.from_mapping({"password": "u1"}))
    opened = pymupdf.open(decrypted)
    try:
        assert not opened.needs_pass
        assert "hello" in opened[0].get_text()
    finally:
        opened.close()


def test_encrypt_requires_password(tmp_path):
    pdf = tmp_path / "in.pdf"
    _make_pdf(pdf)
    with pytest.raises(InvalidOperationInputError, match="user_pw"):
        encrypt_pdf([pdf], tmp_path / "out.pdf", PasswordParams.from_mapping({}))


def test_decrypt_wrong_password_is_rejected(tmp_path):
    import pymupdf

    pdf = tmp_path / "in.pdf"
    _make_pdf(pdf)
    encrypted = tmp_path / "enc.pdf"
    doc = pymupdf.open(pdf)
    doc.save(encrypted, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="u1", owner_pw="o1")
    doc.close()

    with pytest.raises(InvalidOperationInputError, match="密码错误"):
        decrypt_pdf(
            [encrypted], tmp_path / "out.pdf", PasswordParams.from_mapping({"password": "bad"})
        )


def test_redact_removes_text_from_content_layer(tmp_path):
    import pymupdf

    pdf = tmp_path / "in.pdf"
    _make_pdf(pdf, "TOPSECRET hello")
    out = tmp_path / "out.pdf"

    redact_pdf([pdf], out, CleanupParams.from_mapping({"text": "TOPSECRET"}))

    opened = pymupdf.open(out)
    try:
        text = opened[0].get_text()
        assert "TOPSECRET" not in text  # 底层数据真正删除，非视觉遮挡
        assert "hello" in text
    finally:
        opened.close()


def test_redact_requires_known_text(tmp_path):
    pdf = tmp_path / "in.pdf"
    _make_pdf(pdf, "hello")
    with pytest.raises(InvalidOperationInputError, match="未在文档中找到"):
        redact_pdf([pdf], tmp_path / "out.pdf", CleanupParams.from_mapping({"text": "NOPE"}))


def _make_form_pdf(path, field_name: str) -> None:
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    widget = pymupdf.Widget()
    widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
    widget.field_name = field_name
    widget.rect = pymupdf.Rect(50, 50, 250, 80)
    page.add_widget(widget)
    doc.save(path)
    doc.close()


def test_fill_pdf_form_sets_values(tmp_path):
    pdf = tmp_path / "form.pdf"
    _make_form_pdf(pdf, "name")

    out = tmp_path / "filled.pdf"
    fill_pdf_form([pdf], out, {"fields": '{"name": "张三"}'})

    import pymupdf

    opened = pymupdf.open(out)
    try:
        values = [w.field_value for page in opened for w in page.widgets()]
        assert "张三" in values
    finally:
        opened.close()


def test_fill_pdf_form_reports_available_fields(tmp_path):
    pdf = tmp_path / "form.pdf"
    _make_form_pdf(pdf, "name")

    with pytest.raises(InvalidOperationInputError, match="name"):
        fill_pdf_form([pdf], tmp_path / "out.pdf", {"fields": '{"wrong": "x"}'})


def test_optimize_pdf_produces_valid_output(tmp_path):
    import pymupdf
    from PIL import Image

    big_image = tmp_path / "big.png"
    Image.new("RGB", (1600, 1600), "#3366aa").save(big_image)

    pdf = tmp_path / "in.pdf"
    doc = pymupdf.open()
    for _ in range(3):
        page = doc.new_page(width=800, height=800)
        page.insert_image(pymupdf.Rect(50, 50, 750, 750), filename=str(big_image))
    doc.save(pdf)
    doc.close()

    out = tmp_path / "opt.pdf"
    optimize_pdf([pdf], out, OptimizeParams.from_mapping({"level": "high"}))

    opened = pymupdf.open(out)
    try:
        assert opened.page_count == 3
    finally:
        opened.close()
    assert out.stat().st_size > 0


def test_new_security_operations_registered():
    from convert_tool.domain.value_objects import OperationType

    registry = build_operation_registry()
    operations = {item.operation for item in registry.capabilities()}
    assert {
        OperationType.PDF_PASSWORD,
        OperationType.CONTENT_CLEANUP,
        OperationType.FILL_PDF_FORM,
        OperationType.PDF_OPTIMIZE,
    } <= operations


def test_encrypted_pdf_conversion_reports_encryption(tmp_path):
    """加密 PDF 应明确提示「已加密」，不能误报成扫描件。"""
    from convert_tool.domain.value_objects import ConversionKey, FileFormat
    from convert_tool.infrastructure.converters.contracts import ConversionContext
    from convert_tool.infrastructure.converters.factory import build_converter_registry

    plain = tmp_path / "in.pdf"
    _make_pdf(plain)
    encrypted = tmp_path / "enc.pdf"
    encrypt_pdf(
        [plain], encrypted, PasswordParams.from_mapping({"user_pw": "u1", "owner_pw": "o1"})
    )

    key = ConversionKey(FileFormat("pdf"), FileFormat("txt"))
    with pytest.raises(Exception, match="已加密"):
        build_converter_registry().resolve(key).convert(
            ConversionContext(key, encrypted, tmp_path / "out.txt")
        )
