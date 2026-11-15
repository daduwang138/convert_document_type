from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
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
from convert_tool.application.use_cases.queries import (
    BuildResultArchiveUseCase,
    ListCapabilitiesUseCase,
    LocateResultUseCase,
    QueryTasksUseCase,
)
from convert_tool.application.use_cases.transformations import (
    ListTransformationsUseCase,
)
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
    locate_result: LocateResultUseCase
    build_archive: BuildResultArchiveUseCase
    path_for: Callable[[BlobRef], Path]
    path_for_document: Callable[[Document], Path]
    release_result: Callable[[BlobRef], None]


def _get_api(request: Request) -> ApiDependencies:
    return request.app.state.container.api


def endpoint(*names: str) -> Any:
    """生成一个只暴露指定字段的依赖，供单个端点精确注入。"""
    fields = tuple(names)

    def getter(request: Request) -> Any:
        api = _get_api(request)
        return SimpleNamespace(
            **{name: getattr(api, name) for name in fields}
        )

    setattr(getter, "endpoint_fields", fields)
    return Annotated[Any, Depends(getter)]


HealthDep = endpoint("query_tasks")
CapabilitiesDep = endpoint("list_capabilities")
OperationsCatalogDep = endpoint("list_operations")
TransformationsDep = endpoint("list_transformations")
OcrStatusDep = endpoint("ocr_status")
AnalyzeDep = endpoint("upload_policy", "executor", "analyze_document")
SyncOcrDep = endpoint(
    "upload_policy", "executor", "run_ocr", "path_for", "release_result"
)
OcrPipelineDep = endpoint("upload_policy", "executor", "ocr_pipeline")
ConversionsDep = endpoint(
    "upload_policy", "executor", "create_batch", "run_batch"
)
OperationRunDep = endpoint(
    "upload_policy", "executor", "run_operation", "path_for", "release_result"
)
TasksDep = endpoint("query_tasks")
TaskResultDep = endpoint("locate_result", "path_for_document")
TaskCancelDep = endpoint("cancel_task")
ArchiveDep = endpoint("build_archive")
