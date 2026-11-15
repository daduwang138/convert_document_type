from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response
from starlette.background import BackgroundTask

from convert_tool.application.dto import SourceContent
from convert_tool.application.upload import UploadPolicy
from convert_tool.domain.exceptions import UnsupportedOperationError
from convert_tool.domain.value_objects import FileFormat, OperationType

from .dependencies import (
    AnalyzeDep,
    ArchiveDep,
    CapabilitiesDep,
    ConversionsDep,
    HealthDep,
    OcrPipelineDep,
    OcrStatusDep,
    OperationRunDep,
    OperationsCatalogDep,
    SyncOcrDep,
    TaskCancelDep,
    TaskResumeDep,
    TaskResultDep,
    TasksDep,
    TransformationsDep,
    UnderstandDep,
)
from .schemas import (
    ArchiveRequest,
    BatchResponse,
    CapabilityResponse,
    DocumentAnalysisResponse,
    DocumentUnderstandingResponse,
    HealthResponse,
    OcrStatusResponse,
    OperationResponse,
    TaskResponse,
    TransformationResponse,
)

router = APIRouter()


def _stream_size(stream) -> int:
    stream.seek(0, 2)
    size = stream.tell()
    stream.seek(0)
    return size


def _stream_chunks(stream):
    try:
        while True:
            chunk = stream.read(64 * 1024)
            if not chunk:
                break
            yield chunk
    finally:
        stream.close()


def _attachment(filename: str) -> str:
    return f"attachment; filename*=UTF-8''{quote(filename)}"


def _collect_sources(
    files: list[UploadFile], policy: UploadPolicy
) -> list[SourceContent]:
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


@router.get("/health", response_model=HealthResponse)
def health(container: HealthDep):
    snapshots = container.query_tasks.execute(None)
    return HealthResponse(
        tasks=len(snapshots),
        pending=sum(1 for item in snapshots if item.status == "pending"),
        running=sum(1 for item in snapshots if item.status == "running"),
    )


@router.get("/capabilities", response_model=list[CapabilityResponse])
def list_capabilities(container: CapabilitiesDep):
    return [
        CapabilityResponse.from_snapshot(item)
        for item in container.list_capabilities.execute()
    ]


@router.get("/operations", response_model=list[OperationResponse])
def list_operations(container: OperationsCatalogDep):
    return [
        OperationResponse.from_snapshot(item)
        for item in container.list_operations.execute()
    ]


@router.get("/transformations", response_model=list[TransformationResponse])
def list_transformations(container: TransformationsDep):
    return [
        TransformationResponse.from_snapshot(item)
        for item in container.list_transformations.execute()
    ]


@router.get("/ocr/status", response_model=OcrStatusResponse)
def ocr_status(container: OcrStatusDep):
    return OcrStatusResponse.from_snapshot(container.ocr_status.execute())


@router.post("/ocr/analyze", response_model=DocumentAnalysisResponse)
def analyze_document(
    container: AnalyzeDep,
    files: list[UploadFile] = File(...),
):
    sources = _collect_sources(files, container.upload_policy)
    snapshot = container.executor.run(
        lambda: container.analyze_document.execute(sources)
    )
    return DocumentAnalysisResponse.from_snapshot(snapshot)


@router.post("/understand", response_model=DocumentUnderstandingResponse)
def understand_document(
    container: UnderstandDep,
    files: list[UploadFile] = File(...),
):
    sources = _collect_sources(files, container.upload_policy)
    snapshot = container.executor.run(
        lambda: container.parse_document.execute(sources)
    )
    return DocumentUnderstandingResponse.from_snapshot(snapshot)


@router.post("/ocr")
def run_ocr(
    container: SyncOcrDep,
    files: list[UploadFile] = File(...),
    target_format: str = Form("pdf"),
):
    sources = _collect_sources(files, container.upload_policy)
    target = FileFormat(target_format)
    ref, filename = container.executor.run(
        lambda: container.run_ocr.execute(sources, target)
    )
    return FileResponse(
        container.path_for(ref),
        filename=filename,
        media_type="application/octet-stream",
        background=BackgroundTask(container.release_result, ref),
    )


@router.post("/ocr/pipeline", response_model=BatchResponse)
def create_ocr_pipeline(
    background_tasks: BackgroundTasks,
    container: OcrPipelineDep,
    files: list[UploadFile] = File(...),
    target_format: str = Form("pdf"),
):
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
    container: ConversionsDep,
    files: list[UploadFile] = File(...),
    target_format: str = Form(...),
):
    sources = _collect_sources(files, container.upload_policy)
    target = FileFormat(target_format)
    task_ids = container.create_batch.execute(sources, target)
    background_tasks.add_task(
        container.executor.deferred(lambda: container.run_batch.execute(task_ids))
    )
    return BatchResponse(task_ids=list(task_ids))


@router.post("/operations")
def run_operation(
    container: OperationRunDep,
    files: list[UploadFile] = File(...),
    operation: str = Form(...),
):
    try:
        operation_type = OperationType(operation)
    except ValueError as error:
        raise UnsupportedOperationError(f"未知的文档操作: {operation}") from error

    sources = _collect_sources(files, container.upload_policy)
    ref, filename = container.executor.run(
        lambda: container.run_operation.execute(operation_type, sources)
    )
    return FileResponse(
        container.path_for(ref),
        filename=filename,
        media_type="application/octet-stream",
        background=BackgroundTask(container.release_result, ref),
    )


@router.get("/tasks", response_model=list[TaskResponse])
def query_tasks(container: TasksDep, ids: str | None = Query(default=None)):
    task_ids = [item for item in ids.split(",") if item] if ids else None
    return [TaskResponse.from_snapshot(item) for item in container.query_tasks.execute(task_ids)]


@router.get("/tasks/{task_id}/result")
def download_result(task_id: str, container: TaskResultDep):
    document, filename = container.locate_result.execute(task_id)
    return FileResponse(
        container.path_for_document(document),
        filename=filename,
        media_type="application/octet-stream",
    )


@router.post("/tasks/{task_id}/cancel", response_model=TaskResponse)
def cancel_task(task_id: str, container: TaskCancelDep):
    return TaskResponse.from_snapshot(container.cancel_task.execute(task_id))


@router.post("/tasks/{task_id}/resume", response_model=TaskResponse)
def resume_task(
    task_id: str, background: BackgroundTasks, container: TaskResumeDep
):
    snapshot = container.resume_task.execute(task_id)
    background.add_task(container.run_batch.execute, (task_id,))
    return TaskResponse.from_snapshot(snapshot)


@router.post("/tasks/archive")
def download_archive(payload: ArchiveRequest, container: ArchiveDep):
    stream, filename = container.build_archive.execute(payload.task_ids)
    content = b"".join(_stream_chunks(stream))
    return Response(
        content=content,
        media_type="application/zip",
        headers={"Content-Disposition": _attachment(filename)},
    )
