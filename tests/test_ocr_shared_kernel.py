from __future__ import annotations

import io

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
from tests.conftest import ROOT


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


def test_kernel_reports_red_stamp_page_notice():
    from convert_tool.infrastructure.ocr.enhance import RED_STAMP_NOTICE

    page = OcrPage(0, ("正文",), notices=(RED_STAMP_NOTICE,))
    kernel = OcrRecognitionKernel(FakeAnalyzer(), FakeEngine((page,)), FakeWriter())
    messages: list[str] = []

    outcome = kernel.run(
        doc(),
        BlobRef("out.pdf"),
        FileFormat("pdf"),
        on_complete=lambda name, message: messages.append(message),
    )

    assert outcome.low_confidence == 0
    assert "第 1 页检测到红色印章" in outcome.review_note
    assert "建议人工核对" in outcome.review_note
    assert any("红色印章" in message for message in messages)


def test_kernel_flags_repeated_watermark_text_but_not_normal_repeats():
    watermark = OcrPage(0, ("内部资料", "内部资料", "内部资料", "正文"))
    kernel = OcrRecognitionKernel(FakeAnalyzer(), FakeEngine((watermark,)), FakeWriter())
    outcome = kernel.run(doc(), BlobRef("out.pdf"), FileFormat("pdf"))
    assert "第 1 页检测到疑似水印重复文字" in outcome.review_note
    assert "「内部资料」×3" in outcome.review_note

    normal = OcrPage(0, ("是", "是", "是", "姓名", "年龄"))
    kernel = OcrRecognitionKernel(FakeAnalyzer(), FakeEngine((normal,)), FakeWriter())
    outcome = kernel.run(doc(), BlobRef("out.pdf"), FileFormat("pdf"))
    assert outcome.review_note == ""


def test_kernel_flags_camera_watermark_lines_without_dropping():
    page = OcrPage(0, ("正文", "Shot on HUAWEI P50 Pro", "小米 AI 摄影"))
    kernel = OcrRecognitionKernel(FakeAnalyzer(), FakeEngine((page,)), FakeWriter())
    outcome = kernel.run(doc(), BlobRef("out.pdf"), FileFormat("pdf"))
    assert "第 1 页检测到疑似相机水印行" in outcome.review_note
    assert "「Shot on HUAWEI P50 Pro」" in outcome.review_note
    assert "「小米 AI 摄影」" in outcome.review_note

    normal = OcrPage(0, ("HUAWEI 是一家通信设备公司。", "AI 摄影行业报告", "正文"))
    kernel = OcrRecognitionKernel(FakeAnalyzer(), FakeEngine((normal,)), FakeWriter())
    outcome = kernel.run(doc(), BlobRef("out.pdf"), FileFormat("pdf"))
    assert "相机水印" not in outcome.review_note
