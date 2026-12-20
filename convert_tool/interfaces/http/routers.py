from __future__ import annotations

import logging
from collections.abc import Callable, Iterator, Mapping
from inspect import signature
from io import BytesIO
from pathlib import Path
from typing import BinaryIO
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response, StreamingResponse
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from convert_tool.application.dto import (
    SourceContent,
    TaskSnapshot,
    TransformationSnapshot,
)
from convert_tool.application.upload import UploadPolicy, enforce_upload_limits
from convert_tool.application.use_cases.ocr import DocumentAnalysisSnapshot
from convert_tool.domain.exceptions import (
    PdfPasswordInvalidError,
    PdfPasswordRequiredError,
    QueueFullError,
    UnsupportedOperationError,
)
from convert_tool.domain.ports import TaskExecutor
from convert_tool.domain.value_objects import (
    BlobRef,
    FileFormat,
    ImageExportOptions,
    LayoutMode,
    OperationType,
)
from convert_tool.infrastructure.observability_metrics import REGISTRY
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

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
)

logger = logging.getLogger(__name__)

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


class _ReleasingFileResponse(FileResponse):
    """同步接口（OCR / 文档操作）的一次性结果：响应结束或被客户端中断后都释放文件。

    Starlette 的 `FileResponse` 只在响应完整发出后才执行 `background`；客户端中途
    断开时不会执行，结果文件会一直留到 TTL 清理。这里改为在 `finally` 中释放。
    """

    def __init__(self, path: Path, *, release: Callable[[], None], **kwargs) -> None:
        super().__init__(path, **kwargs)
        self._release = release

    async def __call__(self, scope, receive, send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            try:
                self._release()
            except OSError:
                # 文件被占用等场景：交给 TTL 清理，不能用清理失败掩盖响应本身的错误。
                logger.warning("释放一次性结果文件失败，交由 TTL 清理", exc_info=True)


def _one_off_download(container: WorkDep, ref: BlobRef, filename: str) -> FileResponse:
    return _ReleasingFileResponse(
        container.path_for(ref),
        release=lambda: container.release_result(ref),
        filename=filename,
        media_type="application/octet-stream",
    )


def _collect_sources(files: list[UploadFile], policy: UploadPolicy) -> list[SourceContent]:
    if not files:
        raise HTTPException(status_code=400, detail="请至少上传一个文件")

    sources: list[SourceContent] = []
    for upload in files:
        size = _stream_size(upload.file)
        sources.append(
            SourceContent(name=upload.filename or "unnamed", stream=upload.file, size=size)
        )
    enforce_upload_limits(policy, sources)
    return sources


def _prepare_pdf_sources(
    sources: list[SourceContent], password: str | None = None
) -> list[SourceContent]:
    """在上传边界解密加密 PDF，后续所有转换 / OCR 链路都拿到无密码副本。"""
    secret = password or None
    prepared: list[SourceContent] = []
    for source in sources:
        if Path(source.name).suffix.lower() != ".pdf":
            prepared.append(source)
            continue

        raw = source.stream.read()
        source.stream.seek(0)
        pymupdf = load_pymupdf()
        try:
            document = pymupdf.open(stream=raw, filetype="pdf")
        except Exception:
            # 密码预处理只负责解密；损坏或非法的 PDF 交给转换器报告真实错误。
            prepared.append(source)
            continue
        try:
            if not getattr(document, "needs_pass", False):
                prepared.append(source)
                continue
            if not secret:
                raise PdfPasswordRequiredError(source.name)
            if not document.authenticate(secret):
                raise PdfPasswordInvalidError(source.name)
            decrypted = document.tobytes(
                garbage=4,
                deflate=True,
                encryption=pymupdf.PDF_ENCRYPT_NONE,
            )
        finally:
            document.close()
        prepared.append(
            SourceContent(
                name=source.name,
                stream=BytesIO(decrypted),
                size=len(decrypted),
            )
        )
    return prepared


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


def analyze_uploads(
    container: WorkDep, files: list[UploadFile], password: str | None = None
) -> DocumentAnalysisSnapshot:
    """文档解析的入口逻辑；路由只负责把表单字段转成这里的类型化参数。"""
    sources = _prepare_pdf_sources(_collect_sources(files, container.upload_policy), password)
    return container.executor.run(lambda: container.analyze_document.execute(sources))


@router.post("/ocr/analyze", response_model=DocumentAnalysisSnapshot)
def analyze_document(
    container: WorkDep,
    files: list[UploadFile] = File(...),
    password: str | None = Form(None),
):
    return analyze_uploads(container, files, password)


def ocr_uploads(
    container: WorkDep,
    files: list[UploadFile],
    target_format: str,
    password: str | None = None,
):
    sources = _prepare_pdf_sources(_collect_sources(files, container.upload_policy), password)
    target = FileFormat(target_format)
    ref, filename = container.executor.run(lambda: container.run_ocr.execute(sources, target))
    return _one_off_download(container, ref, filename)


@router.post("/ocr")
def run_ocr(
    container: WorkDep,
    files: list[UploadFile] = File(...),
    target_format: str = Form("pdf"),
    password: str | None = Form(None),
):
    return ocr_uploads(container, files, target_format, password)


def schedule_ocr_pipeline(
    background_tasks: BackgroundTasks,
    container: WorkDep,
    files: list[UploadFile],
    target_format: str,
    password: str | None = None,
) -> BatchResponse:
    _ensure_queue_capacity(container.executor)
    sources = _prepare_pdf_sources(_collect_sources(files, container.upload_policy), password)
    target = FileFormat(target_format)
    task_id = container.ocr_pipeline.create(sources, target)
    background_tasks.add_task(
        container.executor.deferred(lambda: container.ocr_pipeline.execute(task_id))
    )
    return BatchResponse(task_ids=[task_id])


@router.post("/ocr/pipeline", response_model=BatchResponse)
def create_ocr_pipeline(
    background_tasks: BackgroundTasks,
    container: WorkDep,
    files: list[UploadFile] = File(...),
    target_format: str = Form("pdf"),
    password: str | None = Form(None),
):
    return schedule_ocr_pipeline(background_tasks, container, files, target_format, password)


def _image_form_text(value: str | None) -> str | None:
    """空串与未传（None）统一视为未设置。"""
    text = value.strip() if value else ""
    return text or None


def _image_form_int(name: str, value: str | None, default: int | None = None) -> int | None:
    text = _image_form_text(value)
    if text is None:
        return default
    try:
        return int(text)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"图片导出参数 {name} 必须是整数") from None


def _image_form_int_or_default(name: str, value: str | None, default: int) -> int:
    resolved = _image_form_int(name, value, default)
    return default if resolved is None else resolved


def _image_form_float(name: str, value: str | None) -> float | None:
    text = _image_form_text(value)
    if text is None:
        return None
    try:
        return float(text)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"图片导出参数 {name} 必须是数字") from None


def _image_form_bool(name: str, value: str | None, default: bool) -> bool:
    text = _image_form_text(value)
    if text is None:
        return default
    lowered = text.lower()
    if lowered in ("true", "1", "yes", "on"):
        return True
    if lowered in ("false", "0", "no", "off"):
        return False
    raise HTTPException(status_code=400, detail=f"图片导出参数 {name} 必须是布尔值")


def _parse_image_options(fields: Mapping[str, str | None]) -> ImageExportOptions | None:
    """`fields` 的键与 `create_conversions` 路由的同名表单参数一一对应。"""
    if all(_image_form_text(value) is None for value in fields.values()):
        return None
    text = _image_form_text
    try:
        return ImageExportOptions(
            preset=text(fields.get("image_preset")) or "custom",
            quality=_image_form_int_or_default("quality", fields.get("quality"), 90),
            target_size_kb=_image_form_int("target_size_kb", fields.get("target_size_kb")),
            width=_image_form_int("width", fields.get("width")),
            height=_image_form_int("height", fields.get("height")),
            dpi=_image_form_float("dpi", fields.get("dpi")),
            rotate=_image_form_int_or_default("rotate", fields.get("rotate"), 0),
            flip=text(fields.get("flip")) or "none",
            background=text(fields.get("background")) or "keep",
            color_mode=text(fields.get("color_mode")) or "auto",
            chroma_subsampling=text(fields.get("chroma_subsampling")) or "auto",
            metadata=text(fields.get("metadata")) or "strip",
            bit_depth=text(fields.get("bit_depth")) or "auto",
            palette_colors=_image_form_int_or_default(
                "palette_colors", fields.get("palette_colors"), 256
            ),
            dither=_image_form_bool("dither", fields.get("dither"), True),
            tiff_compression=text(fields.get("tiff_compression")) or "lzw",
            frames=text(fields.get("frames")) or "all",
            ico_multi_size=_image_form_bool("ico_multi_size", fields.get("ico_multi_size"), False),
            icc=text(fields.get("icc")) or "keep",
        )
    except ValueError as error:
        raise HTTPException(status_code=400, detail=f"图片导出参数错误：{error}") from None


def schedule_conversions(
    background_tasks: BackgroundTasks,
    container: WorkDep,
    files: list[UploadFile],
    target_format: str,
    password: str | None = None,
    layout: str | None = None,
    **image_fields: str | None,
) -> BatchResponse:
    """格式转换的入口逻辑：校验并创建任务，把批次执行登记为后台任务。"""
    _ensure_queue_capacity(container.executor)
    sources = _prepare_pdf_sources(_collect_sources(files, container.upload_policy), password)
    target = FileFormat(target_format)
    try:
        layout_mode = LayoutMode.parse(layout)
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail="版面模式只能是 flow（可编辑）或 fixed（保留原版式）",
        ) from None
    image_options = _parse_image_options(image_fields)
    task_ids = container.create_batch.execute(sources, target, layout_mode, image_options)
    background_tasks.add_task(
        container.executor.deferred(lambda: container.run_batch.execute_batch(task_ids))
    )
    return BatchResponse(task_ids=list(task_ids))


@router.post("/conversions", response_model=BatchResponse)
def create_conversions(
    background_tasks: BackgroundTasks,
    container: WorkDep,
    files: list[UploadFile] = File(...),
    target_format: str = Form(...),
    password: str | None = Form(None),
    layout: str | None = Form(None),
    image_preset: str | None = Form(None),
    quality: str | None = Form(None),
    target_size_kb: str | None = Form(None),
    width: str | None = Form(None),
    height: str | None = Form(None),
    dpi: str | None = Form(None),
    rotate: str | None = Form(None),
    flip: str | None = Form(None),
    background: str | None = Form(None),
    color_mode: str | None = Form(None),
    chroma_subsampling: str | None = Form(None),
    metadata: str | None = Form(None),
    bit_depth: str | None = Form(None),
    palette_colors: str | None = Form(None),
    dither: str | None = Form(None),
    tiff_compression: str | None = Form(None),
    frames: str | None = Form(None),
    ico_multi_size: str | None = Form(None),
    icc: str | None = Form(None),
):
    return schedule_conversions(
        background_tasks,
        container,
        files,
        target_format,
        password,
        layout,
        image_preset=image_preset,
        quality=quality,
        target_size_kb=target_size_kb,
        width=width,
        height=height,
        dpi=dpi,
        rotate=rotate,
        flip=flip,
        background=background,
        color_mode=color_mode,
        chroma_subsampling=chroma_subsampling,
        metadata=metadata,
        bit_depth=bit_depth,
        palette_colors=palette_colors,
        dither=dither,
        tiff_compression=tiff_compression,
        frames=frames,
        ico_multi_size=ico_multi_size,
        icc=icc,
    )


def apply_operation(
    container: WorkDep,
    files: list[UploadFile],
    operation: str,
    params: Mapping[str, str] | None = None,
):
    """文档操作的入口逻辑；`params` 由路由从表单字段收集，只含实际传入的参数。"""
    try:
        operation_type = OperationType(operation)
    except ValueError as error:
        raise UnsupportedOperationError(f"未知的文档操作: {operation}") from error
    sources = _collect_sources(files, container.upload_policy)
    ref, filename = container.executor.run(
        lambda: container.run_operation.execute(operation_type, sources, dict(params or {}))
    )
    return _one_off_download(container, ref, filename)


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
    count: str | None = Form(None),
    per_sheet: str | None = Form(None),
    rows: str | None = Form(None),
    cols: str | None = Form(None),
    overlap_mm: str | None = Form(None),
    toc: str | None = Form(None),
    types: str | None = Form(None),
    dpi: str | None = Form(None),
    template: str | None = Form(None),
    min_fields: str | None = Form(None),
    replacements: str | None = Form(None),
    bookmark: str | None = Form(None),
    direction: str | None = Form(None),
    columns: str | None = Form(None),
    gap: str | None = Form(None),
    background: str | None = Form(None),
    max_width: str | None = Form(None),
    format: str | None = Form(None),
    quality: str | None = Form(None),
    fit: str | None = Form(None),
    page: str | None = Form(None),
    rect: str | None = Form(None),
    x: str | None = Form(None),
    y: str | None = Form(None),
    width: str | None = Form(None),
    anchor: str | None = Form(None),
    style: str | None = Form(None),
    content: str | None = Form(None),
    field_name: str | None = Form(None),
    field_value: str | None = Form(None),
    field_type: str | None = Form(None),
):
    # 参数名直接取自本函数签名，新增 Form 参数即自动进入 params，无需再维护一份字典。
    values = locals()
    params = {name: value for name in _OPERATION_PARAM_NAMES if (value := values[name]) is not None}
    return apply_operation(container, files, operation, params)


# 除 container / files / operation 之外，路由签名的其余参数全是操作参数。
_OPERATION_FIXED_ARGS = frozenset({"container", "files", "operation"})
_OPERATION_PARAM_NAMES = frozenset(signature(run_operation).parameters) - _OPERATION_FIXED_ARGS


@router.get("/tasks", response_model=list[TaskSnapshot])
def query_tasks(
    container: ReadDep,
    response: Response,
    ids: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=1000),
):
    task_ids = list(dict.fromkeys(item for item in ids.split(",") if item)) if ids else None
    if limit is not None:
        response.headers["X-Total-Count"] = str(container.query_tasks.count())
    return list(container.query_tasks.execute(task_ids, limit))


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
