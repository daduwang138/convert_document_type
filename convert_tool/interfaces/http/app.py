from __future__ import annotations

import logging
import re
import time
from contextlib import asynccontextmanager
from typing import Any

import anyio.to_thread
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from convert_tool import __version__
from convert_tool.config.settings import Settings
from convert_tool.domain.exceptions import DomainError
from convert_tool.infrastructure.auth import (
    authenticate,
    validate_binding,
    validate_host,
    validate_origin,
)
from convert_tool.infrastructure.observability import (
    REQUEST_ID,
    configure_logging,
    current_log_file,
    current_request_id,
    new_request_id,
)
from convert_tool.infrastructure.observability_metrics import observe_request

from .container import Container
from .routers import router

logger = logging.getLogger(__name__)

# anyio 线程池上限：默认 40 会被排队的后台批次占满，导致 /api/tasks 轮询拿不到线程。
THREAD_POOL_TOKENS = 120


def _metric_path(request: Request) -> str:
    """路由模板路径，避免 task_id 等动态段造成指标 label 基数无界增长。"""
    route = request.scope.get("route")
    return getattr(route, "path", None) or "unmatched"


def _request_id_of(request: Request) -> str:
    return getattr(request.state, "request_id", None) or current_request_id()


# multipart 的边界与字段头会占用少量体积：超过批量上限这么多倍仍放行，交给落盘后的限额校验。
_BODY_SLACK_RATIO = 0.05
_BODY_SLACK_BYTES = 16 * 1024 * 1024


def body_limit_bytes(settings: Settings) -> int:
    return int(settings.max_batch_mb * 1024 * 1024 * (1 + _BODY_SLACK_RATIO)) + _BODY_SLACK_BYTES


def declared_body_too_large(request: Request, settings: Settings) -> bool:
    """按客户端声明的 Content-Length 提前拒绝明显超限的上传。

    上传限额原本只在请求体完整接收（并可能落盘）之后才校验；这里只拦明显超限的
    请求。分块传输没有声明长度，由内层 UploadBodyLimitMiddleware 边收边计数拦截。
    """
    if request.method not in ("POST", "PUT") or not request.url.path.startswith("/api/"):
        return False
    declared = request.headers.get("content-length", "")
    return declared.isdigit() and int(declared) > body_limit_bytes(settings)


class _BodyTooLargeError(Exception):
    """内部信号：请求体字节数超过上传上限，由 UploadBodyLimitMiddleware 转成 413。"""


def _body_too_large_response(scope: dict[str, Any], max_batch_mb: int) -> JSONResponse:
    return _error_response(
        Request(scope),
        status_code=413,
        code="upload_too_large",
        category="client",
        detail=f"请求体超过 {max_batch_mb} MB 上限；请分批上传，"
        "或调大 CONVERT_MAX_BATCH_MB 后重启服务",
    )


class UploadBodyLimitMiddleware:
    """ASGI 层限制 /api/ 请求体字节数：分块上传在解析 multipart 前即被中止。"""

    def __init__(self, app: Any, limit_bytes: int, max_batch_mb: int) -> None:
        self.app = app
        self._limit_bytes = limit_bytes
        self._max_batch_mb = max_batch_mb

    async def __call__(self, scope, receive, send) -> None:
        if (
            scope["type"] != "http"
            or scope.get("method") not in ("POST", "PUT", "PATCH")
            or not scope.get("path", "").startswith("/api/")
        ):
            await self.app(scope, receive, send)
            return

        received = 0
        response_started = False

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self._limit_bytes:
                    raise _BodyTooLargeError()
            return message

        async def tracking_send(message):
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except _BodyTooLargeError:
            if response_started:
                raise
            response = _body_too_large_response(scope, self._max_batch_mb)
            await response(scope, receive, send)


def _error_response(
    request: Request,
    *,
    status_code: int,
    code: str,
    category: str,
    detail: str,
    context: dict[str, Any] | None = None,
    log_detail: str | None = None,
) -> JSONResponse:
    request_id = _request_id_of(request)
    extra: dict[str, Any] = {
        "request_id": request_id,
        "path": request.url.path,
        "code": code,
    }
    if log_detail is not None:
        extra["error_detail"] = log_detail
    if category == "server":
        logger.error("request_failed", extra=extra)
    else:
        logger.info("request_rejected", extra=extra)
    error: dict[str, Any] = {
        "code": code,
        "category": category,
        "message": detail,
        "request_id": request_id,
    }
    if context:
        error["context"] = context
    return JSONResponse(
        status_code=status_code,
        content={"detail": detail, "error": error},
        headers={"X-Request-ID": request_id},
    )


def _domain_error_handler():
    def handle(request: Request, error: DomainError) -> JSONResponse:
        if getattr(type(error), "internal_signal", False):
            # 内部信号（取消、CAS 冲突）不该被映射成客户端错误，按服务端异常兜底。
            return unexpected_error_response(request, error)
        if error.category == "server":
            detail = "服务内部错误，请查看服务端日志"
            context = None
        else:
            detail = str(error) or error.code
            context = dict(error.context) or None
        return _error_response(
            request,
            status_code=error.status_code,
            code=error.code,
            category=error.category,
            detail=detail,
            context=context,
            log_detail=str(error) if error.category == "server" else None,
        )

    return handle


def _http_error_handler():
    def handle(request: Request, error: StarletteHTTPException) -> JSONResponse:
        status_code = error.status_code
        category = "server" if status_code >= 500 else "client"
        detail = str(error.detail) if error.detail else f"HTTP {status_code}"
        return _error_response(
            request,
            status_code=status_code,
            code=f"http_{status_code}",
            category=category,
            detail=detail if category == "client" else "服务内部错误，请查看服务端日志",
            log_detail=str(error.detail) if category == "server" else None,
        )

    return handle


def _validation_error_handler():
    def handle(request: Request, error: RequestValidationError) -> JSONResponse:
        fields = [".".join(str(part) for part in item.get("loc", ())) for item in error.errors()]
        return _error_response(
            request,
            status_code=422,
            code="validation_error",
            category="client",
            detail="请求参数校验失败",
            context={"fields": fields},
        )

    return handle


def unexpected_error_response(request: Request, error: Exception) -> JSONResponse:
    """同步构造 500 envelope，供中间件与 catch-all handler 共用。"""
    return _error_response(
        request,
        status_code=500,
        code="internal_error",
        category="server",
        detail="服务内部错误，请查看服务端日志",
        log_detail=f"{type(error).__name__}: {error}",
    )


def _unexpected_error_handler():
    return lambda request, error: unexpected_error_response(request, error)


_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def _safe_request_id(value: str | None) -> str:
    """只接受短 ASCII 标识作为客户端传入的请求 ID，防止日志/响应头注入。"""
    if value and _REQUEST_ID_PATTERN.fullmatch(value):
        return value
    return new_request_id()


def begin_request(request: Request):
    request_id = _safe_request_id(request.headers.get("x-request-id"))
    token = REQUEST_ID.set(request_id)
    request.state.request_id = request_id
    return token, request_id, time.perf_counter()


def finish_request(request: Request, response, request_id: str, started: float) -> None:
    response.headers["X-Request-ID"] = request_id
    duration = time.perf_counter() - started
    logger.info(
        "request_completed",
        extra={
            "request_id": request_id,
            "method": request.method,
            "path": request.url.path,
            "status": response.status_code,
            "duration_ms": round(duration * 1000, 1),
        },
    )
    observe_request(request.method, _metric_path(request), response.status_code, duration)


async def observability_middleware(request: Request, call_next):
    token, request_id, started = begin_request(request)
    try:
        settings = request.app.state.settings
        authenticate(request, settings)
        validate_host(request, settings)
        validate_origin(request, settings)
        if declared_body_too_large(request, settings):
            response = _error_response(
                request,
                status_code=413,
                code="upload_too_large",
                category="client",
                detail=f"请求体超过 {settings.max_batch_mb} MB 上限；请分批上传，"
                "或调大 CONVERT_MAX_BATCH_MB 后重启服务",
            )
        else:
            response = await call_next(request)
    except StarletteHTTPException as error:
        # 认证等中间件内抛出的 HTTPException 必须保留原状态码/envelope，
        # 不能被通用 500 兜底吞掉（否则 401 变成 internal_error）。
        response = _http_error_handler()(request, error)
    except Exception as error:
        logger.exception(
            "unhandled_error",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "code": "internal_error",
            },
        )
        response = unexpected_error_response(request, error)
    finally:
        REQUEST_ID.reset(token)
    finish_request(request, response, request_id, started)
    return response


def create_app(settings: Settings | None = None) -> FastAPI:
    configure_logging()
    resolved = settings or Settings.from_env()
    validate_binding(resolved)
    container = Container(resolved)
    try:
        container.start()
    except Exception:
        container.close()
        raise

    logger.info(
        "service_ready host=%s port=%s storage=%s web_dir=%s task_store=%s "
        "concurrency=%s log_file=%s",
        resolved.host,
        resolved.port,
        resolved.storage_dir,
        resolved.web_dir,
        resolved.task_store,
        resolved.max_concurrent_batches,
        current_log_file() or "-",
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # 同步端点与后台任务共用 anyio 线程池，闸门排队也占用线程；
        # 抬高上限并配合路由层队列上限（MAX_ACTIVE_BATCHES），避免轮询被饿死。
        anyio.to_thread.current_default_thread_limiter().total_tokens = THREAD_POOL_TOKENS
        yield
        container.close(timeout=30.0)

    app = FastAPI(
        title="文档格式转换器",
        version=__version__,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    app.state.container = container
    app.state.settings = resolved
    app.include_router(router, prefix="/api")
    # 先加在内层：鉴权/Origin 校验由外层 observability_middleware 先做，再进入请求体计数。
    app.add_middleware(
        UploadBodyLimitMiddleware,
        limit_bytes=body_limit_bytes(resolved),
        max_batch_mb=resolved.max_batch_mb,
    )
    app.middleware("http")(observability_middleware)

    # Starlette 沿 type(exc).__mro__ 查找处理器，注册基类即可覆盖全部子类。
    app.add_exception_handler(DomainError, _domain_error_handler())
    app.add_exception_handler(StarletteHTTPException, _http_error_handler())
    app.add_exception_handler(RequestValidationError, _validation_error_handler())
    app.add_exception_handler(Exception, _unexpected_error_handler())

    if resolved.web_dir.is_dir():
        app.mount("/static", StaticFiles(directory=resolved.web_dir), name="static")

        @app.get("/", include_in_schema=False)
        def index() -> FileResponse:
            return FileResponse(
                resolved.web_dir / "index.html",
                headers={"Cache-Control": "no-cache"},
            )

    return app
