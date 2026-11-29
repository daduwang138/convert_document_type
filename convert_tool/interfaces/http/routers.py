from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.background import BackgroundTask

from convert_tool.application.dto import (
    DocumentInsightSnapshot,
    DocumentUnderstandingSnapshot,
    SourceContent,
    TaskSnapshot,
    TransformationSnapshot,
    UnderstandingExportRequest,
)
from convert_tool.application.upload import UploadPolicy
from convert_tool.application.use_cases.ocr import DocumentAnalysisSnapshot
from convert_tool.domain.exceptions import QueueFullError, UnsupportedOperationError
from convert_tool.domain.ports import TaskExecutor
from convert_tool.domain.value_objects import FileFormat, OperationType
from convert_tool.infrastructure.observability_metrics import REGISTRY

from .dependencies import (
    ArchiveDep,
    ReadDep,
    TaskControlDep,
    WorkDep,
)
from .schemas import (
    ArchiveRequest,
    BatchResponse,
    DeleteResponse,
    HealthResponse,
    UnderstandingExportRequestSchema,
)

router = APIRouter()

# 排队中的后台批次会占用 anyio 线程池线程；上限须明显低于线程池容量
# （app.THREAD_POOL_TOKENS），给同步端点与 /api/tasks 轮询留出余量。
MAX_ACTIVE_BATCHES = 50

# 归档流式下载的分块大小。
_STREAM_CHUNK_BYTES = 64 * 1024


def _ensure_queue_capacity(executor: TaskExecutor) -> None:
    if executor.active >= MAX_ACTIVE_BATCHES:
        raise QueueFullError(
            f"任务队列已满（{MAX_ACTIVE_BATCHES} 批），请等待现有任务完成后再提交",
            active=executor.active,
        )


def _stream_size(stream: BinaryIO) -> int:
    stream.seek(0, 2)
    size = stream.tell()
    stream.seek(0)
    return size


def _stream_chunks(stream: BinaryIO) -> Iterator[bytes]:
    try:
        while True:
            chunk = stream.read(_STREAM_CHUNK_BYTES)
            if not chunk:
                break
            yield chunk
    finally:
        stream.close()


def _attachment(filename: str) -> str:
    return f"attachment; filename*=UTF-8''{quote(filename)}"


def _collect_sources(files: list[UploadFile], policy: UploadPolicy) -> list[SourceContent]:
    if not files:
        raise HTTPException(status_code=400, detail="请至少上传一个文件")

    limit = policy.single_limit_bytes
    batch_limit = policy.batch_limit_bytes
    sources: list[SourceContent] = []
    total = 0
    for upload in files:
        size = _stream_size(upload.file)
        if size > limit:
            raise HTTPException(
                status_code=413,
                detail=f"文件 {upload.filename} 超过 {policy.max_upload_mb} MB 限制",
            )
        total += size
        if total > batch_limit:
            raise HTTPException(
                status_code=413,
                detail=f"本次上传总量超过 {policy.max_batch_mb} MB 限制",
            )
        sources.append(
            SourceContent(name=upload.filename or "unnamed", stream=upload.file, size=size)
        )
    return sources


@router.get("/metrics", include_in_schema=False)
def metrics():
    return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)


@router.get("/health", response_model=HealthResponse)
def health(container: ReadDep):
    snapshots = container.query_tasks.execute(None)
    return HealthResponse(
        tasks=len(snapshots),
        pending=sum(1 for item in snapshots if item.status == "pending"),
        running=sum(1 for item in snapshots if item.status == "running"),
    )


@router.get("/transformations", response_model=list[TransformationSnapshot])
def list_transformations(container: ReadDep):
    return list(container.list_transformations.execute())


@router.post("/ocr/analyze", response_model=DocumentAnalysisSnapshot)
def analyze_document(
    container: WorkDep,
    files: list[UploadFile] = File(...),
):
    sources = _collect_sources(files, container.upload_policy)
    return container.executor.run(lambda: container.analyze_document.execute(sources))


@router.post("/understand", response_model=DocumentUnderstandingSnapshot)
def understand_document(
    container: WorkDep,
    files: list[UploadFile] = File(...),
):
    sources = _collect_sources(files, container.upload_policy)
    return container.executor.run(lambda: container.parse_document.execute(sources))


@router.post("/understand/export")
def export_understanding(container: WorkDep, payload: UnderstandingExportRequestSchema):
    request = UnderstandingExportRequest(
        insights=tuple(DocumentInsightSnapshot(**item.model_dump()) for item in payload.insights),
        review_notes=payload.review_notes,
        source_name=payload.source_name,
    )
    content = container.export_understanding.execute(request)
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": _attachment(f"{Path(payload.source_name).stem}_解析.docx")},
    )


@router.post("/ocr")
def run_ocr(
    container: WorkDep,
    files: list[UploadFile] = File(...),
    target_format: str = Form("pdf"),
):
    sources = _collect_sources(files, container.upload_policy)
    target = FileFormat(target_format)
    ref, filename = container.executor.run(lambda: container.run_ocr.execute(sources, target))
    return FileResponse(
        container.path_for(ref),
        filename=filename,
        media_type="application/octet-stream",
        background=BackgroundTask(container.release_result, ref),
    )


@router.post("/ocr/pipeline", response_model=BatchResponse)
def create_ocr_pipeline(
    background_tasks: BackgroundTasks,
    container: WorkDep,
    files: list[UploadFile] = File(...),
    target_format: str = Form("pdf"),
):
    _ensure_queue_capacity(container.executor)
    sources = _collect_sources(files, container.upload_policy)
    target = FileFormat(target_format)
    task_id = container.ocr_pipeline.create(sources, target)
    background_tasks.add_task(
        container.executor.deferred(lambda: container.ocr_pipeline.execute(task_id))
    )
    return BatchResponse(task_ids=[task_id])


@router.post("/conversions", response_model=BatchResponse)
def create_conversions(
    background_tasks: BackgroundTasks,
    container: WorkDep,
    files: list[UploadFile] = File(...),
    target_format: str = Form(...),
):
    _ensure_queue_capacity(container.executor)
    sources = _collect_sources(files, container.upload_policy)
    target = FileFormat(target_format)
    task_ids = container.create_batch.execute(sources, target)
    background_tasks.add_task(
        container.executor.deferred(lambda: container.run_batch.execute_batch(task_ids))
    )
    return BatchResponse(task_ids=list(task_ids))


@router.post("/operations")
def run_operation(
    container: WorkDep,
    files: list[UploadFile] = File(...),
    operation: str = Form(...),
    position: str | None = Form(None),
    start: str | None = Form(None),
    angle: str | None = Form(None),
    left: str | None = Form(None),
    right: str | None = Form(None),
    top: str | None = Form(None),
    bottom: str | None = Form(None),
    text: str | None = Form(None),
    opacity: str | None = Form(None),
    user_pw: str | None = Form(None),
    owner_pw: str | None = Form(None),
    password: str | None = Form(None),
    fields: str | None = Form(None),
    level: str | None = Form(None),
    context_lines: str | None = Form(None),
    threshold: str | None = Form(None),
    action: str | None = Form(None),
    mode: str | None = Form(None),
    pages: str | None = Form(None),
    types: str | None = Form(None),
    dpi: str | None = Form(None),
    template: str | None = Form(None),
    min_fields: str | None = Form(None),
):
    try:
        operation_type = OperationType(operation)
    except ValueError as error:
        raise UnsupportedOperationError(f"未知的文档操作: {operation}") from error

    params = {
        key: value
        for key, value in {
            "position": position,
            "start": start,
            "angle": angle,
            "left": left,
            "right": right,
            "top": top,
            "bottom": bottom,
            "text": text,
            "opacity": opacity,
            "user_pw": user_pw,
            "owner_pw": owner_pw,
            "password": password,
            "fields": fields,
            "level": level,
            "context_lines": context_lines,
            "threshold": threshold,
            "action": action,
            "mode": mode,
            "pages": pages,
            "types": types,
            "dpi": dpi,
            "template": template,
            "min_fields": min_fields,
        }.items()
        if value is not None
    }
    sources = _collect_sources(files, container.upload_policy)
    ref, filename = container.executor.run(
        lambda: container.run_operation.execute(operation_type, sources, params)
    )
    return FileResponse(
        container.path_for(ref),
        filename=filename,
        media_type="application/octet-stream",
        background=BackgroundTask(container.release_result, ref),
    )


@router.get("/tasks", response_model=list[TaskSnapshot])
def query_tasks(container: ReadDep, ids: str | None = Query(default=None)):
    task_ids = [item for item in ids.split(",") if item] if ids else None
    return list(container.query_tasks.execute(task_ids))


@router.get("/tasks/{task_id}/result")
def download_result(task_id: str, container: ReadDep):
    document, filename = container.locate_result.execute(task_id)
    return FileResponse(
        container.path_for_document(document),
        filename=filename,
        media_type="application/octet-stream",
    )


@router.post("/tasks/{task_id}/cancel", response_model=TaskSnapshot)
def cancel_task(task_id: str, container: TaskControlDep):
    return container.cancel_task.execute(task_id)


@router.post("/tasks/{task_id}/resume", response_model=TaskSnapshot)
def resume_task(task_id: str, background: BackgroundTasks, container: TaskControlDep):
    _ensure_queue_capacity(container.executor)
    snapshot = container.resume_task.execute(task_id)
    background.add_task(
        container.executor.deferred(lambda: container.run_batch.execute_batch((task_id,)))
    )
    return snapshot


@router.delete("/tasks/{task_id}", response_model=DeleteResponse)
def delete_task(task_id: str, container: TaskControlDep) -> DeleteResponse:
    return DeleteResponse(deleted=container.delete_tasks.execute((task_id,)))


@router.delete("/tasks", response_model=DeleteResponse)
def delete_tasks(container: TaskControlDep, ids: str = Query(default="")) -> DeleteResponse:
    task_ids = tuple(item for item in ids.split(",") if item)
    if not task_ids:
        raise HTTPException(status_code=400, detail="缺少要删除的任务 ID")
    return DeleteResponse(deleted=container.delete_tasks.execute(task_ids))


@router.post("/tasks/archive")
def download_archive(payload: ArchiveRequest, container: ArchiveDep):
    stream, filename = container.build_archive.execute(payload.task_ids)
    return StreamingResponse(
        _stream_chunks(stream),
        media_type="application/zip",
        headers={"Content-Disposition": _attachment(filename)},
    )
