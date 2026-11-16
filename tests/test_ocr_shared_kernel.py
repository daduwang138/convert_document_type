from __future__ import annotations

import io
from pathlib import Path

import pytest

from convert_tool.application.dto import SourceContent
from convert_tool.application.use_cases.ocr import RunOcrUseCase
from convert_tool.application.use_cases.ocr_kernel import (
    OcrRecognitionKernel,
    OcrRequestPolicy,
)
from convert_tool.domain.exceptions import (
    ConversionError,
    InvalidOperationInputError,
    OcrUnavailableError,
)
from convert_tool.domain.value_objects import (
    BlobRef,
    Document,
    DocumentAnalysis,
    FileFormat,
    OcrLine,
    OcrPage,
    OcrStatus,
)
from convert_tool.infrastructure.persistence.local_storage import LocalFileStorage

ROOT = Path(__file__).resolve().parents[1]


class FakeAnalyzer:
    def __init__(self, page_count: int = 1) -> None:
        self.page_count = page_count
        self.calls = 0

    def analyze(self, document: Document) -> DocumentAnalysis:
        self.calls += 1
        return DocumentAnalysis(
            page_count=self.page_count,
            text_pages=0,
            scanned_pages=self.page_count,
        )


class FakeEngine:
    def __init__(self, pages=()) -> None:
        self.pages = pages

    @property
    def status(self) -> OcrStatus:
        return OcrStatus("fake", True)

    def recognize(self, document: Document):
        return self.pages


class FakeWriter:
    def __init__(self, storage=None) -> None:
        self.calls = 0
        self._storage = storage

    def write(self, document, pages, ref, target) -> None:
        self.calls += 1
        if self._storage is not None:
            self._storage.path_of_ref(ref).write_text("result", encoding="utf-8")


def doc() -> Document:
    return Document("src", "a.pdf", FileFormat("pdf"), 10)


def source_of(name: str = "a.pdf") -> SourceContent:
    data = b"%PDF-1.4 sample"
    return SourceContent(name=name, stream=io.BytesIO(data), size=len(data))


def test_both_paths_use_shared_policy_and_kernel():
    ocr = (ROOT / "convert_tool" / "application" / "use_cases" / "ocr.py").read_text(
        encoding="utf-8"
    )
    pipeline = (ROOT / "convert_tool" / "application" / "use_cases" / "ocr_pipeline.py").read_text(
        encoding="utf-8"
    )

    for source in (ocr, pipeline):
        assert "OcrRequestPolicy.validate" in source
        assert "OcrRecognitionKernel" in source
        assert "if not status.available" not in source
        assert "self._engine.recognize(" not in source
        assert "self._writer.write(" not in source
        assert "只支持输出 pdf / txt" not in source


def test_policy_validates_all_four_rules():
    available = OcrStatus("fake", True)
    with pytest.raises(OcrUnavailableError):
        OcrRequestPolicy.validate(
            OcrStatus("none", False, "缺少运行时"), [source_of()], FileFormat("pdf")
        )
    with pytest.raises(InvalidOperationInputError, match="一次只处理"):
        OcrRequestPolicy.validate(available, [], FileFormat("pdf"))
    with pytest.raises(InvalidOperationInputError, match="只接受 PDF"):
        OcrRequestPolicy.validate(available, [source_of("a.txt")], FileFormat("pdf"))
    with pytest.raises(InvalidOperationInputError, match="只支持输出"):
        OcrRequestPolicy.validate(available, [source_of()], FileFormat("docx"))
    OcrRequestPolicy.validate(available, [source_of()], FileFormat("txt"))


def test_kernel_reports_stage_sequence():
    events: list[tuple] = []
    kernel = OcrRecognitionKernel(FakeAnalyzer(), FakeEngine((OcrPage(0, ("x",)),)), FakeWriter())

    outcome = kernel.run(
        doc(),
        BlobRef("out.pdf"),
        FileFormat("pdf"),
        on_start=lambda name: events.append(("start", name)),
        on_complete=lambda name, message: events.append(("complete", name, message)),
    )

    assert [event[1] for event in events if event[0] == "start"] == [
        "detect",
        "recognize",
        "write",
    ]
    assert [event[1] for event in events if event[0] == "complete"] == [
        "detect",
        "recognize",
        "write",
    ]
    assert outcome.low_confidence == 0
    assert outcome.review_note == ""


def test_kernel_rejects_pdf_without_pages():
    engine = FakeEngine((OcrPage(0, ("x",)),))
    writer = FakeWriter()
    kernel = OcrRecognitionKernel(FakeAnalyzer(page_count=0), engine, writer)

    with pytest.raises(ConversionError, match="没有可处理的页面"):
        kernel.run(doc(), BlobRef("out.pdf"), FileFormat("pdf"))
    assert writer.calls == 0


def test_kernel_computes_review_note():
    line = OcrLine("模糊", (1.0, 1.0, 2.0, 2.0), 0.3)
    kernel = OcrRecognitionKernel(
        FakeAnalyzer(), FakeEngine((OcrPage(0, ("模糊",), (line,)),)), FakeWriter()
    )
    notes: list[str] = []

    outcome = kernel.run(
        doc(),
        BlobRef("out.pdf"),
        FileFormat("pdf"),
        on_complete=lambda name, message: notes.append(message),
    )

    assert outcome.low_confidence == 1
    assert "1 行低于置信度阈值 0.60" in outcome.review_note
    assert any("建议人工校对" in note for note in notes)


def test_synchronous_ocr_now_detects_empty_pdf(tmp_path):
    storage = LocalFileStorage(tmp_path)
    use_case = RunOcrUseCase(
        storage,
        FakeEngine((OcrPage(0, ("x",)),)),
        FakeWriter(),
        FakeAnalyzer(page_count=0),
    )

    with pytest.raises(ConversionError, match="没有可处理的页面"):
        use_case.execute([source_of()], FileFormat("pdf"))

    assert not list((tmp_path / "blobs").glob("*"))


def test_synchronous_ocr_runs_same_three_stages(tmp_path):
    storage = LocalFileStorage(tmp_path)
    analyzer = FakeAnalyzer()
    writer = FakeWriter(storage)
    use_case = RunOcrUseCase(
        storage,
        FakeEngine(
            (
                OcrPage(
                    0,
                    ("识别",),
                ),
            )
        ),
        writer,
        analyzer,
    )

    ref, filename = use_case.execute([source_of()], FileFormat("txt"))

    assert analyzer.calls == 1
    assert writer.calls == 1
    assert isinstance(ref, BlobRef)
    assert filename == "ocr_result.txt"
