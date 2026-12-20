from __future__ import annotations

import inspect
import io
from pathlib import Path

from convert_tool.application.use_cases.operations import RunDocumentOperationUseCase
from convert_tool.application.use_cases.queries import LocateResultUseCase
from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.exceptions import StorageError
from convert_tool.domain.ports import (
    DocumentAnalyzer,
    OcrEngine,
    OperationRunner,
    ResultStore,
    SearchableDocumentWriter,
    UploadStore,
)
from convert_tool.domain.value_objects import (
    BlobRef,
    Document,
    FileFormat,
    OperationType,
)
from convert_tool.infrastructure.converters.pdf import _pymupdf
from convert_tool.infrastructure.operations.factory import build_operation_registry
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from tests.conftest import NOW, ROOT
from tests.fixtures.in_memory_task_repository import (
    InMemoryTaskRepository,
)

from .conftest import FakeStorage


def test_domain_ports_have_no_path_semantics():
    source = (ROOT / "convert_tool/domain/ports.py").read_text(encoding="utf-8")
    assert "pathlib" not in source
    assert "Path" not in source


def test_application_layer_has_no_path_semantics():
    for path in (ROOT / "convert_tool/application").rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        assert "pathlib" not in source, path
        assert "Path" not in source, path


def test_upload_store_no_longer_exposes_path_resolution():
    methods = {name for name in vars(UploadStore) if not name.startswith("_")}
    assert "path_of" not in methods


def test_result_store_returns_opaque_handle():
    signature = str(inspect.signature(ResultStore.allocate_result))
    assert "BlobRef" in signature
    assert "Path" not in signature


def test_adapter_ports_accept_domain_handles():
    assert "Document" in str(inspect.signature(DocumentAnalyzer.analyze))
    assert "Document" in str(inspect.signature(OcrEngine.recognize))
    assert "BlobRef" in str(inspect.signature(SearchableDocumentWriter.write))
    assert "Document" in str(inspect.signature(OperationRunner.run))
    assert "BlobRef" in str(inspect.signature(OperationRunner.run))


def test_blob_ref_carries_only_opaque_token():
    ref = BlobRef("abc.pdf")
    assert ref.token == "abc.pdf"
    assert set(vars(ref)) == {"token"}


def test_blob_ref_rejects_path_traversal_tokens():
    import pytest

    for token in ("", ".", "..", "../secret", "a/b", "a\\b"):
        with pytest.raises(StorageError):
            BlobRef(token)


def make_pdf(path: Path, text: str) -> None:
    pymupdf = _pymupdf()
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 200), text)
    document.save(path)
    document.close()


def source_of(path: Path):
    from convert_tool.application.dto import SourceContent

    return SourceContent(
        name=path.name,
        stream=io.BytesIO(path.read_bytes()),
        size=path.stat().st_size,
    )


def test_run_operation_returns_blob_ref(tmp_path):
    first, second = tmp_path / "a.pdf", tmp_path / "b.pdf"
    make_pdf(first, "first")
    make_pdf(second, "second")
    storage = LocalFileStorage(tmp_path / "blobs")
    registry = build_operation_registry(storage)
    use_case = RunDocumentOperationUseCase(registry, registry, storage)

    ref, filename = use_case.execute(
        OperationType.MANAGE_PAGES,
        [source_of(first), source_of(second)],
        {"action": "merge"},
    )

    assert isinstance(ref, BlobRef)
    assert not isinstance(ref, Path)
    assert filename == "managed.pdf"
    assert storage.path_of_ref(ref).exists()


def test_locate_result_returns_document_handle():
    storage = FakeStorage()
    storage.blobs["r1"] = b"converted"
    tasks = InMemoryTaskRepository()
    task = ConversionTask.create(
        "t1",
        Document("src", "a.txt", FileFormat("txt"), 1),
        FileFormat("docx"),
        NOW,
    )
    task.start(NOW)
    task.complete(Document("r1", "a.docx", FileFormat("docx"), 9), NOW)
    tasks.add(task)

    document, filename = LocateResultUseCase(tasks, storage).execute("t1")

    assert isinstance(document, Document)
    assert document.name == "a.docx"
    assert filename == "a.docx"
