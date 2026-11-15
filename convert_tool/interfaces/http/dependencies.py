from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Callable

from fastapi import Depends, Request

from convert_tool.application.upload import UploadPolicy
from convert_tool.application.use_cases.cancellation import CancelTaskUseCase
from convert_tool.application.use_cases.conversion import (
    CreateConversionBatchUseCase,
    RunBatchUseCase,
)
from convert_tool.application.use_cases.ocr import (
    AnalyzeDocumentUseCase,
    ListOcrStatusUseCase,
    RunOcrUseCase,
)
from convert_tool.application.use_cases.ocr_pipeline import OcrPipelineUseCase
from convert_tool.application.use_cases.operations import (
    ListOperationsUseCase,
    RunDocumentOperationUseCase,
)
from convert_tool.application.use_cases.resume import ResumeTaskUseCase
from convert_tool.application.use_cases.queries import (
    BuildResultArchiveUseCase,
    ListCapabilitiesUseCase,
    LocateResultUseCase,
    QueryTasksUseCase,
)
from convert_tool.application.use_cases.transformations import (
    ListTransformationsUseCase,
)
from convert_tool.application.use_cases.understanding import ParseDocumentUseCase
from convert_tool.domain.ports import TaskExecutor
from convert_tool.domain.value_objects import BlobRef, Document


@dataclass(frozen=True)
class ApiDependencies:
    """组合根的装配契约：接口层可见的全部依赖，端点不应整体注入。"""

    upload_policy: UploadPolicy
    executor: TaskExecutor
    create_batch: CreateConversionBatchUseCase
    run_batch: RunBatchUseCase
    list_capabilities: ListCapabilitiesUseCase
    list_operations: ListOperationsUseCase
    list_transformations: ListTransformationsUseCase
    ocr_status: ListOcrStatusUseCase
    analyze_document: AnalyzeDocumentUseCase
    run_ocr: RunOcrUseCase
    ocr_pipeline: OcrPipelineUseCase
    run_operation: RunDocumentOperationUseCase
    query_tasks: QueryTasksUseCase
    cancel_task: CancelTaskUseCase
    resume_task: ResumeTaskUseCase
    parse_document: ParseDocumentUseCase
    locate_result: LocateResultUseCase
    build_archive: BuildResultArchiveUseCase
    path_for: Callable[[BlobRef], Path]
    path_for_document: Callable[[Document], Path]
    release_result: Callable[[BlobRef], None]


@dataclass(frozen=True)
class HealthView:
    query_tasks: QueryTasksUseCase


@dataclass(frozen=True)
class CapabilitiesView:
    list_capabilities: ListCapabilitiesUseCase


@dataclass(frozen=True)
class OperationsCatalogView:
    list_operations: ListOperationsUseCase


@dataclass(frozen=True)
class TransformationsView:
    list_transformations: ListTransformationsUseCase


@dataclass(frozen=True)
class OcrStatusView:
    ocr_status: ListOcrStatusUseCase


@dataclass(frozen=True)
class AnalyzeView:
    upload_policy: UploadPolicy
    executor: TaskExecutor
    analyze_document: AnalyzeDocumentUseCase


@dataclass(frozen=True)
class SyncOcrView:
    upload_policy: UploadPolicy
    executor: TaskExecutor
    run_ocr: RunOcrUseCase
    path_for: Callable[[BlobRef], Path]
    release_result: Callable[[BlobRef], None]


@dataclass(frozen=True)
class OcrPipelineView:
    upload_policy: UploadPolicy
    executor: TaskExecutor
    ocr_pipeline: OcrPipelineUseCase


@dataclass(frozen=True)
class ConversionsView:
    upload_policy: UploadPolicy
    executor: TaskExecutor
    create_batch: CreateConversionBatchUseCase
    run_batch: RunBatchUseCase


@dataclass(frozen=True)
class OperationRunView:
    upload_policy: UploadPolicy
    executor: TaskExecutor
    run_operation: RunDocumentOperationUseCase
    path_for: Callable[[BlobRef], Path]
    release_result: Callable[[BlobRef], None]


@dataclass(frozen=True)
class TasksView:
    query_tasks: QueryTasksUseCase


@dataclass(frozen=True)
class TaskResultView:
    locate_result: LocateResultUseCase
    path_for_document: Callable[[Document], Path]


@dataclass(frozen=True)
class TaskCancelView:
    cancel_task: CancelTaskUseCase


@dataclass(frozen=True)
class TaskResumeView:
    resume_task: ResumeTaskUseCase
    run_batch: RunBatchUseCase


@dataclass(frozen=True)
class ArchiveView:
    build_archive: BuildResultArchiveUseCase


@dataclass(frozen=True)
class UnderstandView:
    upload_policy: UploadPolicy
    executor: TaskExecutor
    parse_document: ParseDocumentUseCase


def _get_api(request: Request) -> ApiDependencies:
    return request.app.state.container.api


def endpoint(view_type: type) -> Any:
    """按 dataclass 字段生成精确依赖；字段集合由类型定义而非手写字符串决定。"""
    fields = tuple(view_type.__dataclass_fields__)

    def getter(request: Request) -> Any:
        api = _get_api(request)
        return view_type(**{name: getattr(api, name) for name in fields})

    setattr(getter, "endpoint_fields", fields)
    setattr(getter, "endpoint_view", view_type)
    return Annotated[view_type, Depends(getter)]


HealthDep = endpoint(HealthView)
CapabilitiesDep = endpoint(CapabilitiesView)
OperationsCatalogDep = endpoint(OperationsCatalogView)
TransformationsDep = endpoint(TransformationsView)
OcrStatusDep = endpoint(OcrStatusView)
AnalyzeDep = endpoint(AnalyzeView)
SyncOcrDep = endpoint(SyncOcrView)
OcrPipelineDep = endpoint(OcrPipelineView)
ConversionsDep = endpoint(ConversionsView)
OperationRunDep = endpoint(OperationRunView)
TasksDep = endpoint(TasksView)
TaskResultDep = endpoint(TaskResultView)
TaskCancelDep = endpoint(TaskCancelView)
TaskResumeDep = endpoint(TaskResumeView)
ArchiveDep = endpoint(ArchiveView)
UnderstandDep = endpoint(UnderstandView)

ENDPOINT_VIEWS: tuple[type, ...] = (
    HealthView,
    CapabilitiesView,
    OperationsCatalogView,
    TransformationsView,
    OcrStatusView,
    AnalyzeView,
    SyncOcrView,
    OcrPipelineView,
    ConversionsView,
    OperationRunView,
    TasksView,
    TaskResultView,
    TaskCancelView,
    TaskResumeView,
    ArchiveView,
    UnderstandView,
)


def validate_endpoints(api: ApiDependencies) -> None:
    """启动时校验所有端点视图的字段与装配类型。"""
    from typing import get_type_hints

    hints = get_type_hints(ApiDependencies)
    available = set(ApiDependencies.__dataclass_fields__)
    for view_type in ENDPOINT_VIEWS:
        missing = set(view_type.__dataclass_fields__) - available
        if missing:
            raise RuntimeError(
                f"{view_type.__name__} 引用了不存在的依赖: {sorted(missing)}"
            )
        for name in view_type.__dataclass_fields__:
            value = getattr(api, name, None)
            if value is None:
                raise RuntimeError(
                    f"{view_type.__name__}.{name} 未在组合根中装配"
                )
            declared = hints.get(name)
            if isinstance(declared, type):
                try:
                    matches = isinstance(value, declared)
                except TypeError:
                    matches = True
                if not matches:
                    raise RuntimeError(
                        f"{view_type.__name__}.{name} 装配类型错误: "
                        f"期望 {declared.__name__}，实际 {type(value).__name__}"
                    )
