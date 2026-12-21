from __future__ import annotations

import asyncio
import logging
import mmap
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from typing import Annotated, BinaryIO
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
    EncryptedPdfOperationError,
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
    TaskKind,
)
from convert_tool.infrastructure.observability_metrics import REGISTRY
from convert_tool.infrastructure.pymupdf_compat import load_pymupdf

from .dependencies import (
    ArchiveDep,
    ReadDep,
    TaskControlDep,
    WorkDep,
)
from .form_params import (
    OPERATION_PARAMS,
    ImageOptionsForm,
    OperationForm,
    provided,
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
    """同步接口（OCR）的一次性结果：响应结束或被客户端中断后都释放文件。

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


# 小于该阈值的 PDF 直接读入内存即可；大文件用 mmap 交给 PyMuPDF，避免整份拷贝。
_PDF_INLINE_READ_BYTES = 8 * 1024 * 1024


@contextmanager
def _open_pdf_preview(source: SourceContent):
    """打开 PDF 做加密/密码检查；大文件走 mmap，不把整份文件读进 Python 内存。"""
    pymupdf = load_pymupdf()
    stream = source.stream
    mm = None
    view = None
    document = None
    try:
        stream.seek(0)
        if source.size > _PDF_INLINE_READ_BYTES:
            try:
                fileno = stream.fileno()
            except (AttributeError, OSError, ValueError):
                fileno = None
            if fileno is not None:
                try:
                    mm = mmap.mmap(fileno, 0, access=mmap.ACCESS_READ)
                except (OSError, ValueError):
                    mm = None
        if mm is not None and mm.size() > 0:
            view = memoryview(mm)
            document = pymupdf.open(stream=view, filetype="pdf")
        else:
            document = pymupdf.open(stream=stream.read(), filetype="pdf")
        yield document
    finally:
        try:
            stream.seek(0)
        finally:
            if document is not None:
                document.close()
            if view is not None:
                view.release()
            if mm is not None:
                mm.close()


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

        try:
            with _open_pdf_preview(source) as document:
                if not getattr(document, "needs_pass", False):
                    prepared.append(source)
                    continue
                if not secret:
                    raise PdfPasswordRequiredError(source.name)
                if not document.authenticate(secret):
                    raise PdfPasswordInvalidError(source.name)
                pymupdf = load_pymupdf()
                decrypted = document.tobytes(
                    garbage=4,
                    deflate=True,
                    encryption=pymupdf.PDF_ENCRYPT_NONE,
                )
        except (PdfPasswordRequiredError, PdfPasswordInvalidError):
            raise
        except Exception:
            # 密码预处理只负责解密；损坏或非法的 PDF 交给转换器报告真实错误。
            prepared.append(source)
            continue
        prepared.append(
            SourceContent(
                name=source.name,
                stream=BytesIO(decrypted),
                size=len(decrypted),
            )
        )
    return prepared


def _reject_encrypted_pdf_sources(sources: list[SourceContent]) -> None:
    """文档操作没有统一的密码输入口：加密 PDF 在入口直接拦截，避免在底层 pymupdf 调用处泛化失败。"""
    for source in sources:
        if Path(source.name).suffix.lower() != ".pdf":
            continue
        try:
            with _open_pdf_preview(source) as document:
                locked = bool(getattr(document, "needs_pass", False))
        except Exception:
            # 损坏或非法的 PDF 交给操作自身报告真实错误。
            continue
        if locked:
            raise EncryptedPdfOperationError(source.name)


@router.get("/metrics", include_in_schema=False)
def metrics():
    return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)


@router.get("/health", response_model=HealthResponse)
def health(container: ReadDep):
    counts = container.query_tasks.status_counts()
    return HealthResponse(
        tasks=sum(counts.values()),
        pending=counts.get("pending", 0),
        running=counts.get("running", 0),
    )


@router.get("/transformations", response_model=list[TransformationSnapshot])
def list_transformations(container: ReadDep):
    return list(container.list_transformations.execute())


def analyze_uploads(
    container: WorkDep, files: list[UploadFile], password: str | None = None
) -> DocumentAnalysisSnapshot:
    """文档解析的入口逻辑；路由只负责把表单字段转成这里的类型化参数。"""
    _ensure_queue_capacity(container.executor)
    sources = _prepare_pdf_sources(_collect_sources(files, container.upload_policy), password)
    return container.executor.run(lambda: container.analyze_document.execute(sources))


@router.post("/ocr/analyze", response_model=DocumentAnalysisSnapshot)
async def analyze_document(
    container: WorkDep,
    files: list[UploadFile] = File(...),
    password: str | None = Form(None),
):
    # 同步 OCR/分析会阻塞等待并发闸门；放到独立线程池，避免占住 anyio 线程池里的轮询线程。
    return await asyncio.to_thread(analyze_uploads, container, files, password)


def ocr_uploads(
    container: WorkDep,
    files: list[UploadFile],
    target_format: str,
    password: str | None = None,
):
    _ensure_queue_capacity(container.executor)
    sources = _prepare_pdf_sources(_collect_sources(files, container.upload_policy), password)
    target = FileFormat(target_format)
    ref, filename = container.executor.run(lambda: container.run_ocr.execute(sources, target))
    return _one_off_download(container, ref, filename)


@router.post("/ocr")
async def run_ocr(
    container: WorkDep,
    files: list[UploadFile] = File(...),
    target_format: str = Form("pdf"),
    password: str | None = Form(None),
):
    return await asyncio.to_thread(ocr_uploads, container, files, target_format, password)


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
    # 批次本身不占闸门：批内每个任务在 ExecuteConversionUseCase 里各自申请槽位。
    background_tasks.add_task(
        container.executor.deferred(
            lambda: container.run_batch.execute_batch(task_ids), gated=False
        )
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
    *,
    image: Annotated[ImageOptionsForm, Form()],
):
    return schedule_conversions(
        background_tasks,
        container,
        files,
        target_format,
        password,
        layout,
        **provided(image),
    )


def submit_operation(
    container: WorkDep,
    files: list[UploadFile],
    operation: str,
    params: Mapping[str, str] | None = None,
) -> str:
    """文档操作的入口逻辑：创建任务并立即返回 task_id，执行由后台任务推进。

    `params` 由路由从表单字段收集，只含实际传入的参数。
    """
    try:
        operation_type = OperationType(operation)
    except ValueError as error:
        raise UnsupportedOperationError(f"未知的文档操作: {operation}") from error
    sources = _collect_sources(files, container.upload_policy)
    # 「加密 / 解除密码」本身就要接收加密 PDF（password 是现有密码），其余操作直接拒绝。
    if operation_type is not OperationType.PDF_PASSWORD:
        _reject_encrypted_pdf_sources(sources)
    return container.run_operation_task.create(operation_type, sources, dict(params or {}))


@router.post("/operations", response_model=BatchResponse)
def run_operation(
    background_tasks: BackgroundTasks,
    container: WorkDep,
    files: list[UploadFile] = File(...),
    operation: str = Form(...),
    *,
    form: Annotated[OperationForm, Form()],
):
    _ensure_queue_capacity(container.executor)
    task_id = submit_operation(container, files, operation, provided(form))
    background_tasks.add_task(
        container.executor.deferred(lambda: container.run_operation_task.execute(task_id))
    )
    return BatchResponse(task_ids=[task_id])


# 除 container / files / operation 之外，操作参数名统一由 form_params.OPERATION_PARAMS 声明。
_OPERATION_PARAM_NAMES = frozenset(OPERATION_PARAMS)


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
    if snapshot.kind == TaskKind.OPERATION.value:
        background.add_task(
            container.executor.deferred(lambda: container.run_operation_task.execute(task_id))
        )
    elif snapshot.kind == TaskKind.OCR_PIPELINE.value:
        background.add_task(
            container.executor.deferred(lambda: container.ocr_pipeline.execute(task_id))
        )
    else:
        background.add_task(
            container.executor.deferred(
                lambda: container.run_batch.execute_batch((task_id,)), gated=False
            )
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
