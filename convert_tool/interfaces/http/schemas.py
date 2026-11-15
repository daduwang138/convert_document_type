from __future__ import annotations

from dataclasses import asdict

from pydantic import BaseModel, Field

from convert_tool.application.dto import (
    CapabilitySnapshot,
    DocumentInsightSnapshot,
    DocumentUnderstandingSnapshot,
    TaskSnapshot,
)
from convert_tool.application.use_cases.ocr import (
    DocumentAnalysisSnapshot,
    OcrStatusSnapshot,
)
from convert_tool.application.use_cases.operations import OperationSnapshot
from convert_tool.application.use_cases.transformations import TransformationSnapshot


class CapabilityResponse(BaseModel):
    source: str
    target: str
    label: str
    quality: str
    available: bool
    reason: str

    @classmethod
    def from_snapshot(cls, snapshot: CapabilitySnapshot) -> CapabilityResponse:
        return cls(**asdict(snapshot))


class StageResponse(BaseModel):
    name: str
    label: str
    status: str
    progress: int
    message: str


class TaskResponse(BaseModel):
    id: str
    source_name: str
    source_format: str
    target_format: str
    status: str
    progress: int
    result_name: str | None = None
    error: str | None = None
    created_at: str
    updated_at: str
    stages: list[StageResponse] = Field(default_factory=list)
    current_stage: str | None = None
    cancel_requested: bool = False
    artifact_names: list[str] = Field(default_factory=list)
    error_code: str | None = None
    resumable: bool = False

    @classmethod
    def from_snapshot(cls, snapshot: TaskSnapshot) -> TaskResponse:
        return cls(**asdict(snapshot))


class BatchResponse(BaseModel):
    task_ids: list[str]


class OperationResponse(BaseModel):
    operation: str
    label: str
    result_name: str
    result_format: str
    min_files: int
    max_files: int | None = None
    available: bool
    reason: str
    quality: str = "high"

    @classmethod
    def from_snapshot(cls, snapshot: OperationSnapshot) -> OperationResponse:
        return cls(**asdict(snapshot))


class TransformationResponse(BaseModel):
    kind: str
    source: str
    target: str
    identifier: str
    label: str
    quality: str
    available: bool
    reason: str
    min_files: int
    max_files: int | None = None
    result_name: str | None = None

    @classmethod
    def from_snapshot(cls, snapshot: TransformationSnapshot) -> TransformationResponse:
        return cls(**asdict(snapshot))


class OcrStatusResponse(BaseModel):
    engine: str
    available: bool
    reason: str

    @classmethod
    def from_snapshot(cls, snapshot: OcrStatusSnapshot) -> OcrStatusResponse:
        return cls(**asdict(snapshot))


class DocumentAnalysisResponse(BaseModel):
    page_count: int
    text_pages: int
    scanned_pages: int
    block_count: int
    needs_ocr: bool
    preview: list[str] = Field(default_factory=list)
    region_counts: dict[str, int] = Field(default_factory=dict)
    formula_notes: list[str] = Field(default_factory=list)

    @classmethod
    def from_snapshot(
        cls, snapshot: DocumentAnalysisSnapshot
    ) -> DocumentAnalysisResponse:
        return cls(
            page_count=snapshot.page_count,
            text_pages=snapshot.text_pages,
            scanned_pages=snapshot.scanned_pages,
            block_count=snapshot.block_count,
            needs_ocr=snapshot.needs_ocr,
            preview=list(snapshot.preview),
            region_counts=dict(snapshot.region_counts),
            formula_notes=list(snapshot.formula_notes),
        )


class HealthResponse(BaseModel):
    status: str = "ok"
    tasks: int = 0
    pending: int = 0
    running: int = 0


MAX_ARCHIVE_TASKS = 50


class ArchiveRequest(BaseModel):
    task_ids: list[str] = Field(min_length=1, max_length=MAX_ARCHIVE_TASKS)


class DocumentInsightResponse(BaseModel):
    kind: str
    text: str
    page: int
    bbox: list[float] | None = None
    key: str | None = None
    value: str | None = None
    note: str = ""

    @classmethod
    def from_snapshot(
        cls, snapshot: DocumentInsightSnapshot
    ) -> DocumentInsightResponse:
        return cls(
            kind=snapshot.kind,
            text=snapshot.text,
            page=snapshot.page,
            bbox=list(snapshot.bbox) if snapshot.bbox else None,
            key=snapshot.key,
            value=snapshot.value,
            note=snapshot.note,
        )


class DocumentUnderstandingResponse(BaseModel):
    page_count: int
    provider: str
    summary: str
    insights: list[DocumentInsightResponse] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    @classmethod
    def from_snapshot(
        cls, snapshot: DocumentUnderstandingSnapshot
    ) -> DocumentUnderstandingResponse:
        return cls(
            page_count=snapshot.page_count,
            provider=snapshot.provider,
            summary=snapshot.summary,
            insights=[
                DocumentInsightResponse.from_snapshot(item)
                for item in snapshot.insights
            ],
            warnings=list(snapshot.warnings),
        )
