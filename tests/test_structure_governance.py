from __future__ import annotations

import inspect
import io
import sys
import types
from pathlib import Path

import pytest

from convert_tool.application.dto import SourceContent
from convert_tool.application.use_cases import conversion, queries
from convert_tool.application.use_cases import ocr as ocr_uc
from convert_tool.application.use_cases.ocr import (
    AnalyzeDocumentUseCase,
    DocumentAnalysisSnapshot,
    OcrStatusSnapshot,
)
from convert_tool.application.use_cases.operations import OperationSnapshot
from convert_tool.application.use_cases.transformation_sources import (
    OperationTransformationSource,
)
from convert_tool.application.use_cases.transformations import (
    ListTransformationsUseCase,
)
from convert_tool.domain.ports import (
    BlobCleaner,
    FileStorage,
    ResultStore,
    UploadStore,
)
from convert_tool.domain.value_objects import OperationType, Quality
from convert_tool.infrastructure.analysis.pdf_analysis import PyMuPdfDocumentAnalyzer
from convert_tool.infrastructure.converters.pdf import _pymupdf
from convert_tool.infrastructure.ocr.engines import RapidOcrEngine
from convert_tool.infrastructure.ocr.factory import build_ocr_engine
from convert_tool.infrastructure.operations.factory import build_operation_registry
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage
from convert_tool.interfaces.http.schemas import (
    DocumentAnalysisResponse,
    OperationResponse,
)


def _methods(protocol) -> set[str]:
    return {name for name in vars(protocol) if not name.startswith("_")}


def test_storage_ports_are_split_by_role():
    assert _methods(UploadStore) == {
        "store_upload",
        "read_bytes",
        "discard",
        "exists",
    }
    assert _methods(ResultStore) == {
        "allocate_result",
        "publish_result",
        "validate_result",
        "release_result",
    }
    assert _methods(BlobCleaner) == {"purge_stale"}
    assert _methods(FileStorage) == set()


def test_use_cases_declare_narrow_dependencies():
    assert "UploadStore" in str(inspect.signature(conversion.CreateConversionBatchUseCase.__init__))
    assert "UploadStore" in str(inspect.signature(queries.LocateResultUseCase.__init__))
    assert "UploadStore" in str(inspect.signature(ocr_uc.AnalyzeDocumentUseCase.__init__))


def make_pdf(path: Path) -> None:
    pymupdf = _pymupdf()
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 200), "content")
    document.save(path)
    document.close()


def test_analysis_snapshot_region_counts_are_readonly(tmp_path):
    pdf = tmp_path / "a.pdf"
    make_pdf(pdf)
    storage = LocalFileStorage(tmp_path / "blobs")
    use_case = AnalyzeDocumentUseCase(storage, PyMuPdfDocumentAnalyzer(storage))

    snapshot = use_case.execute(
        [
            SourceContent(
                name="a.pdf",
                stream=io.BytesIO(pdf.read_bytes()),
                size=pdf.stat().st_size,
            )
        ]
    )

    assert snapshot.region_counts.get("text", 0) > 0
    with pytest.raises(TypeError):
        snapshot.region_counts["text"] = 999


def test_response_projects_readonly_mapping_into_isolated_dict():
    snapshot = DocumentAnalysisSnapshot(
        page_count=1,
        text_pages=1,
        scanned_pages=0,
        block_count=1,
        needs_ocr=False,
        preview=(),
    )

    response = DocumentAnalysisResponse.from_snapshot(snapshot)

    assert isinstance(response.region_counts, dict)
    response.region_counts["injected"] = 1
    assert "injected" not in snapshot.region_counts


def test_operation_capability_declares_quality():
    registry = build_operation_registry()
    capability = registry.require(OperationType.MERGE_PDF)

    assert capability.quality is Quality.HIGH
    snapshot = OperationSnapshot.from_capability(capability)
    assert snapshot.quality == "high"
    assert OperationResponse.from_snapshot(snapshot).quality == "high"


def test_transformation_view_uses_capability_quality():
    class FakeOperations:
        def execute(self):
            return (
                OperationSnapshot(
                    operation="merge_pdf",
                    label="合并",
                    result_name="merged.pdf",
                    result_format="pdf",
                    min_files=2,
                    max_files=None,
                    available=True,
                    reason="",
                    quality="best_effort",
                ),
            )

    class FakeConversions:
        def execute(self):
            return ()

    class FakeStatus:
        def execute(self):
            return OcrStatusSnapshot(engine="none", available=False, reason="")

    items = ListTransformationsUseCase([OperationTransformationSource(FakeOperations())]).execute()

    assert items[0].kind == "operation"
    assert items[0].quality == "best_effort"


def test_rapidocr_branch_reports_ignored_languages(monkeypatch):
    monkeypatch.setitem(
        sys.modules, "rapidocr_onnxruntime", types.ModuleType("rapidocr_onnxruntime")
    )

    engine = build_ocr_engine(("chi_sim", "eng"))

    assert isinstance(engine, RapidOcrEngine)
    assert "chi_sim+eng" in engine.status.reason
    assert "不生效" in engine.status.reason
