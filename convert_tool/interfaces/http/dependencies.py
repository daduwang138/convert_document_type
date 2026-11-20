"""端点依赖：组合根装配出的依赖清单，按端点用途切成四个粗粒度视图。

每个视图只声明该用途真正需要的字段，路由函数因此拿不到与它无关的用例。
字段完整性由 dataclass 构造与 mypy 静态检查保证，不再做运行时反射校验。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, Request

from convert_tool.application.upload import UploadPolicy
from convert_tool.application.use_cases.cancellation import CancelTaskUseCase
from convert_tool.application.use_cases.conversion import (
    CreateConversionBatchUseCase,
    ExecuteConversionUseCase,
)
from convert_tool.application.use_cases.deletion import DeleteTasksUseCase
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
from convert_tool.application.use_cases.resume import ResumeTaskUseCase
from convert_tool.application.use_cases.transformations import (
    ListTransformationsUseCase,
)
from convert_tool.application.use_cases.understanding import ParseDocumentUseCase
from convert_tool.application.use_cases.understanding_export import ExportUnderstandingDocxUseCase
from convert_tool.domain.ports import TaskExecutor
from convert_tool.domain.value_objects import BlobRef, Document


@dataclass(frozen=True)
class ApiDependencies:
    """组合根的装配契约：接口层可见的全部依赖。"""

    upload_policy: UploadPolicy
    executor: TaskExecutor
    create_batch: CreateConversionBatchUseCase
    run_batch: ExecuteConversionUseCase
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
    delete_tasks: DeleteTasksUseCase
    parse_document: ParseDocumentUseCase
    export_understanding: ExportUnderstandingDocxUseCase
    locate_result: LocateResultUseCase
    build_archive: BuildResultArchiveUseCase
    path_for: Callable[[BlobRef], Path]
    path_for_document: Callable[[Document], Path]
    release_result: Callable[[BlobRef], None]


@dataclass(frozen=True)
class ReadView:
    """只读端点：查询任务与能力，不持有执行器与上传策略。"""

    query_tasks: QueryTasksUseCase
    list_transformations: ListTransformationsUseCase
    locate_result: LocateResultUseCase
    path_for_document: Callable[[Document], Path]


@dataclass(frozen=True)
class WorkView:
    """会触发工作的端点：接收上传、调度执行、写出结果。"""

    upload_policy: UploadPolicy
    executor: TaskExecutor
    create_batch: CreateConversionBatchUseCase
    run_batch: ExecuteConversionUseCase
    ocr_pipeline: OcrPipelineUseCase
    run_operation: RunDocumentOperationUseCase
    analyze_document: AnalyzeDocumentUseCase
    run_ocr: RunOcrUseCase
    parse_document: ParseDocumentUseCase
    export_understanding: ExportUnderstandingDocxUseCase
    path_for: Callable[[BlobRef], Path]
    release_result: Callable[[BlobRef], None]


@dataclass(frozen=True)
class TaskControlView:
    """任务生命周期控制：取消、续传与删除。"""

    cancel_task: CancelTaskUseCase
    resume_task: ResumeTaskUseCase
    delete_tasks: DeleteTasksUseCase
    run_batch: ExecuteConversionUseCase
    executor: TaskExecutor


@dataclass(frozen=True)
class ArchiveView:
    """结果打包下载。"""

    build_archive: BuildResultArchiveUseCase


def _get_api(request: Request) -> ApiDependencies:
    return request.app.state.container.api


def _view(view_type: type) -> Any:
    """按 dataclass 字段生成依赖：字段集合由类型定义，而非手写字符串。"""
    fields = tuple(view_type.__dataclass_fields__)  # type: ignore[attr-defined]

    def getter(request: Request) -> Any:
        api = _get_api(request)
        return view_type(**{name: getattr(api, name) for name in fields})

    getter.endpoint_fields = fields  # type: ignore[attr-defined]
    getter.endpoint_view = view_type  # type: ignore[attr-defined]
    return Annotated[view_type, Depends(getter)]


ReadDep = _view(ReadView)
WorkDep = _view(WorkView)
TaskControlDep = _view(TaskControlView)
ArchiveDep = _view(ArchiveView)
