from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from fastapi import UploadFile

from convert_tool.application.dto import SourceContent
from convert_tool.application.use_cases.operations import RunDocumentOperationUseCase
from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import (
    ConversionError,
    EncryptedPdfOperationError,
    InvalidOperationInputError,
    UnsupportedOperationError,
)
from convert_tool.domain.value_objects import (
    ConversionKey,
    Document,
    FileFormat,
    OperationType,
    TaskStatus,
)
from convert_tool.infrastructure.converters.contracts import ConversionContext
from convert_tool.infrastructure.converters.pdf import PdfToTextConverter
from convert_tool.infrastructure.operations.factory import build_operation_registry
from convert_tool.infrastructure.persistence.json_task_repository import (
    JsonFileTaskRepository,
)
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from convert_tool.interfaces.http.container import Container
from convert_tool.interfaces.http.routers import submit_operation
from tests.conftest import NOW, settings_for


def pymupdf_module():
    from convert_tool.infrastructure.converters.pdf import _pymupdf

    return _pymupdf()


def make_pdf(path: Path, pages: int, text: str | None = "page") -> None:
    pymupdf = pymupdf_module()
    document = pymupdf.open()
    for index in range(pages):
        page = document.new_page()
        if text:
            page.insert_text((72, 72), f"{text} {index + 1}")
    document.save(path)
    document.close()


def make_image_pdf(path: Path, tmp_path: Path) -> None:
    from PIL import Image

    image_path = tmp_path / "scan.png"
    Image.new("RGB", (40, 40), "white").save(image_path)
    pymupdf = pymupdf_module()
    document = pymupdf.open()
    page = document.new_page()
    page.insert_image(page.rect, filename=str(image_path))
    document.save(path)
    document.close()


def source(path: Path) -> SourceContent:
    return SourceContent(
        name=path.name,
        stream=io.BytesIO(path.read_bytes()),
        size=path.stat().st_size,
    )


def run_case(
    tmp_path: Path,
    operation: OperationType,
    files: list[Path],
    params: dict[str, str] | None = None,
):
    storage = LocalFileStorage(tmp_path / "blobs")
    registry = build_operation_registry(storage)
    use_case = RunDocumentOperationUseCase(registry, registry, storage)
    ref, filename = use_case.execute(operation, [source(path) for path in files], params)
    return storage.path_of_ref(ref), filename


def test_merge_pdfs(tmp_path):
    pymupdf = pymupdf_module()
    first, second = tmp_path / "a.pdf", tmp_path / "b.pdf"
    make_pdf(first, 1, "A")
    make_pdf(second, 1, "B")

    target, filename = run_case(
        tmp_path, OperationType.MANAGE_PAGES, [first, second], {"action": "merge"}
    )

    assert filename == "managed.pdf"
    document = pymupdf.open(target)
    try:
        assert document.page_count == 2
    finally:
        document.close()


def test_merge_pdfs_preserves_bookmarks_with_page_offset(tmp_path):
    """合并带书签的 PDF 时，书签层级保留且目标页按前置文档页数偏移。"""
    pymupdf = pymupdf_module()
    first, second = tmp_path / "a.pdf", tmp_path / "b.pdf"
    for path, tag in ((first, "A"), (second, "B")):
        document = pymupdf.open()
        for index in range(3):
            page = document.new_page()
            page.insert_text((72, 100), f"{tag}{index + 1}")
        document.set_toc([[1, f"{tag} Ch1", 1], [2, f"{tag} Sub", 2]])
        document.save(str(path))
        document.close()

    target, _ = run_case(tmp_path, OperationType.MANAGE_PAGES, [first, second], {"action": "merge"})

    document = pymupdf.open(target)
    try:
        assert document.get_toc() == [
            [1, "A Ch1", 1],
            [2, "A Sub", 2],
            [1, "B Ch1", 4],
            [2, "B Sub", 5],
        ]
    finally:
        document.close()


def test_split_pdf_into_zip(tmp_path):
    source_pdf = tmp_path / "source.pdf"
    make_pdf(source_pdf, 2)

    target, filename = run_case(tmp_path, OperationType.SPLIT_PDF, [source_pdf])

    assert filename == "pages.zip"
    with zipfile.ZipFile(target) as archive:
        assert archive.namelist() == ["page_001.pdf", "page_002.pdf"]


def test_compress_pdf(tmp_path):
    source_pdf = tmp_path / "source.pdf"
    make_pdf(source_pdf, 2)

    target, filename = run_case(tmp_path, OperationType.PDF_OPTIMIZE, [source_pdf])

    assert filename == "optimized.pdf"
    assert target.read_bytes().startswith(b"%PDF")


def test_multiple_images_to_single_pdf(tmp_path):
    pytest.importorskip("PIL")
    from PIL import Image

    first, second = tmp_path / "1.png", tmp_path / "2.png"
    Image.new("RGB", (30, 20), "red").save(first)
    Image.new("RGB", (30, 20), "blue").save(second)
    pymupdf = pymupdf_module()

    target, filename = run_case(tmp_path, OperationType.IMAGES_TO_PDF, [first, second])

    assert filename == "merged_images.pdf"
    document = pymupdf.open(target)
    try:
        assert document.page_count == 2
    finally:
        document.close()


def test_operation_rejects_wrong_file_count(tmp_path):
    single = tmp_path / "a.pdf"
    make_pdf(single, 1)
    with pytest.raises(InvalidOperationInputError):
        run_case(tmp_path, OperationType.PDF_COMPARE, [single])


def test_operation_rejects_unknown_type(tmp_path):
    container = Container(settings_for(tmp_path))
    upload = UploadFile(file=io.BytesIO(b"x"), filename="a.pdf", size=1)
    with pytest.raises(UnsupportedOperationError):
        submit_operation(container, [upload], "no_such_operation")


def make_encrypted_pdf(path: Path, password: str = "u1") -> Path:
    pymupdf = pymupdf_module()
    document = pymupdf.open()
    document.new_page().insert_text((72, 72), "secret content")
    data = document.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw=password, owner_pw="o1")
    document.close()
    path.write_bytes(data)
    return path


def test_operation_rejects_encrypted_pdf_with_clear_guidance(tmp_path):
    """合并 / 拆分 / 旋转等操作没有密码入口：加密 PDF 要在入口给出明确下一步，而不是底层异常。"""
    encrypted = make_encrypted_pdf(tmp_path / "locked.pdf")
    container = Container(settings_for(tmp_path))
    upload = UploadFile(
        file=io.BytesIO(encrypted.read_bytes()),
        filename="locked.pdf",
        size=encrypted.stat().st_size,
    )

    with pytest.raises(EncryptedPdfOperationError) as caught:
        submit_operation(container, [upload], "rotate_pdf", {"angle": "90"})

    assert caught.value.code == "pdf_encrypted_unsupported"
    assert "已加密" in caught.value.message
    assert "解密" in caught.value.message
    assert container.query_tasks.count() == 0, "被拦截时不应创建任务"


def test_pdf_password_operation_still_accepts_encrypted_pdf(tmp_path):
    """「加密 / 解除密码」本身就要接收加密 PDF（password 是现有密码），不能被入口拦截。"""
    encrypted = make_encrypted_pdf(tmp_path / "locked.pdf")
    container = Container(settings_for(tmp_path))
    upload = UploadFile(
        file=io.BytesIO(encrypted.read_bytes()),
        filename="locked.pdf",
        size=encrypted.stat().st_size,
    )

    task_id = submit_operation(
        container, [upload], "pdf_password", {"action": "decrypt", "password": "u1"}
    )

    assert container.query_tasks.count() == 1
    assert task_id


def test_operation_still_accepts_plain_pdf(tmp_path):
    """普通 PDF 不误伤：入口检测后流已复位，任务照常创建。"""
    plain = tmp_path / "plain.pdf"
    make_pdf(plain, 2)
    container = Container(settings_for(tmp_path))
    upload = UploadFile(
        file=io.BytesIO(plain.read_bytes()),
        filename="plain.pdf",
        size=plain.stat().st_size,
    )

    task_id = submit_operation(container, [upload], "rotate_pdf", {"angle": "90"})

    assert container.query_tasks.count() == 1
    assert task_id


def test_operation_capabilities_are_listed(tmp_path):
    container = Container(settings_for(tmp_path))
    items = container.list_operations.execute()
    assert len(items) == 24
    assert {item.operation for item in items} == {
        "manage_pages",
        "split_pdf",
        "rotate_pdf",
        "crop_pdf",
        "add_page_numbers",
        "add_watermark",
        "images_to_pdf",
        "merge_documents",
        "merge_documents_images",
        "merge_word",
        "merge_presentation",
        "image_collage",
        "pdf_optimize",
        "pdf_password",
        "content_cleanup",
        "fill_pdf_form",
        "pdf_edit_text",
        "pdf_edit_content",
        "pdf_annotations",
        "pdf_compare",
        "pdf_outline",
        "extract_fields",
        "invoice_ledger",
        "classify_archive",
    }
    # PDF/A 已并入「压缩与优化」，缺 Ghostscript 时在执行期给出明确原因。
    assert all(item.available for item in items)


def test_pdf_without_text_layer_is_rejected(tmp_path):
    pdf_path = tmp_path / "scanned.pdf"
    make_image_pdf(pdf_path, tmp_path)
    target = tmp_path / "out.txt"

    with pytest.raises(ConversionError, match="文本层"):
        PdfToTextConverter().convert(
            ConversionContext(
                key=ConversionKey(FileFormat("pdf"), FileFormat("txt")),
                source_path=pdf_path,
                target_path=target,
            )
        )
    assert not target.exists()


def test_task_repository_survives_restart(tmp_path):
    path = tmp_path / "storage" / "tasks.json"
    repository = JsonFileTaskRepository(path)
    task = ConversionTask.create(
        "t1",
        Document("src", "a.txt", FileFormat("txt"), 1),
        FileFormat("docx"),
        NOW,
    )
    task.start(NOW)
    task.fail("boom", NOW)
    repository.add(task)

    reloaded = JsonFileTaskRepository(path)
    loaded = reloaded.get("t1")
    assert loaded is not None
    assert loaded.status is TaskStatus.FAILED
    assert loaded.error == "boom"
    assert loaded.source.name == "a.txt"
    assert len(reloaded.list_all()) == 1
