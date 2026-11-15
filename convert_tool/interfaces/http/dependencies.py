from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Callable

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
    """接口层可见的最小依赖集合，代替把整个组合根注入端点。"""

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


def _get_upload_policy(request: Request) -> UploadPolicy:
    return request.app.state.container.upload_policy


ContainerDep = Annotated[ApiDependencies, Depends(_get_api)]
UploadPolicyDep = Annotated[UploadPolicy, Depends(_get_upload_policy)]
