from __future__ import annotations

from dataclasses import dataclass
from typing import BinaryIO

from convert_tool.domain.entities import ConversionTask
from convert_tool.domain.value_objects import (
    Capability,
    OperationCapability,
)


@dataclass(frozen=True)
class OperationSnapshot:
    operation: str
    label: str
    result_name: str
    result_format: str
    min_files: int
    max_files: int | None
    available: bool
    reason: str
    quality: str = "high"
    category: str = "其他"

    @classmethod
    def from_capability(cls, capability: OperationCapability) -> OperationSnapshot:
        return cls(
            operation=capability.operation.value,
            label=capability.label,
            result_name=capability.result_name,
            result_format=str(capability.result_format),
            min_files=capability.min_files,
            max_files=capability.max_files,
            available=capability.available,
            reason=capability.reason,
            quality=capability.quality.value,
            category=capability.category,
        )


@dataclass(frozen=True)
class SourceContent:
    name: str
    stream: BinaryIO
    size: int = 0


@dataclass(frozen=True)
class StageSnapshot:
    name: str
    label: str
    status: str
    progress: int
    message: str


@dataclass(frozen=True)
class TaskSnapshot:
    id: str
    source_name: str
    source_format: str
    target_format: str
    status: str
    progress: int
    result_name: str | None
    error: str | None
    created_at: str
    updated_at: str
    stages: tuple[StageSnapshot, ...] = ()
    current_stage: str | None = None
    cancel_requested: bool = False
    artifact_names: tuple[str, ...] = ()
    error_code: str | None = None
    resumable: bool = False
    # 文档操作任务的类型（如 manage_pages / pdf_compare）；格式转换任务为 None。
    operation: str | None = None
    # 任务类型：conversion / operation / ocr_pipeline（续传按此分派）。
    kind: str = "conversion"
    # 产物形态摘要：reflow / mixed / fixed / raster；非 PDF→Word 或未完成为 None。
    artifact_kind: str | None = None
    textbox_ratio: float | None = None
    table_count: int | None = None
    page_count_match: bool | None = None
    source_pages: int | None = None
    output_pages: int | None = None
    # 用户提交的落版方式（flow / fixed / None 自动）；用于前端区分显式固定版式与自动落版。
    layout: str | None = None

    @classmethod
    def from_task(cls, task: ConversionTask) -> TaskSnapshot:
        artifact = task.artifact_info
        return cls(
            id=task.id,
            source_name=task.source.name,
            source_format=str(task.source.format),
            target_format=str(task.target_format),
            status=task.status.value,
            progress=task.progress,
            result_name=task.result.name if task.result else None,
            error=task.error,
            created_at=task.created_at.isoformat(),
            updated_at=task.updated_at.isoformat(),
            stages=tuple(
                StageSnapshot(
                    name=stage.name,
                    label=stage.label,
                    status=stage.status.value,
                    progress=stage.progress,
                    message=stage.message,
                )
                for stage in task.stages
            ),
            current_stage=task.current_stage,
            cancel_requested=task.cancel_requested,
            artifact_names=tuple(artifact.name for artifact in task.artifacts),
            error_code=task.error_code,
            operation=task.operation.value if task.operation else None,
            kind=task.kind.value,
            artifact_kind=artifact.kind if artifact else None,
            textbox_ratio=artifact.textbox_ratio if artifact else None,
            table_count=artifact.table_count if artifact else None,
            page_count_match=artifact.page_count_match if artifact else None,
            source_pages=artifact.source_pages if artifact else None,
            output_pages=artifact.output_pages if artifact else None,
            layout=task.layout.value if task.layout else None,
        )


@dataclass(frozen=True)
class TransformationSnapshot:
    """统一「可执行转换」视图：格式转换 / 文档操作 / OCR 的公共投影。"""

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
    # 界面分组用（文档操作按此分组）；转换/OCR 等其余类型为空串。
    category: str = ""
    # 非阻断提示：外部工具保真更好时的引导文案，空串表示无提示。
    hint: str = ""


@dataclass(frozen=True)
class CapabilitySnapshot:
    source: str
    target: str
    label: str
    quality: str
    available: bool
    reason: str
    hint: str = ""

    @classmethod
    def from_capability(cls, capability: Capability) -> CapabilitySnapshot:
        return cls(
            source=str(capability.key.source),
            target=str(capability.key.target),
            label=capability.label,
            quality=capability.quality.value,
            available=capability.available,
            reason=capability.reason,
            hint=capability.hint,
        )
