from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from convert_tool.config.settings import Settings
from convert_tool.domain.exceptions import DomainError
from convert_tool.infrastructure.observability import (
    REQUEST_ID,
    current_request_id,
    new_request_id,
)

from .container import Container
from .routers import router

logger = logging.getLogger(__name__)


def _domain_error_types() -> set[type[DomainError]]:
    found: set[type[DomainError]] = set()
    pending = [DomainError]
    while pending:
        parent = pending.pop()
        for child in parent.__subclasses__():
            if child not in found:
                found.add(child)
                pending.append(child)
    return found


def _domain_error_handler():
    def handle(request: Request, error: DomainError) -> JSONResponse:
        request_id = getattr(request.state, "request_id", None) or current_request_id()
        if error.category == "server":
            logger.error(
                "request_failed code=%s request_id=%s path=%s error=%s",
                error.code, request_id, request.url.path, error,
            )
            detail = "服务内部错误，请查看服务端日志"
        else:
            logger.info(
                "request_rejected code=%s request_id=%s path=%s",
                error.code, request_id, request.url.path,
            )
            detail = str(error) or error.code
        return JSONResponse(
            status_code=error.status_code,
            content={
                "detail": detail,
                "error": {
                    "code": error.code,
                    "category": error.category,
                    "message": detail,
                    "request_id": request_id,
                },
            },
            headers={"X-Request-ID": request_id},
        )

    return handle


def begin_request(request: Request):
    request_id = request.headers.get("x-request-id") or new_request_id()
    token = REQUEST_ID.set(request_id)
    request.state.request_id = request_id
    return token, request_id, time.perf_counter()


def finish_request(
    request: Request, response, request_id: str, started: float
) -> None:
    response.headers["X-Request-ID"] = request_id
    logger.info(
        "request_completed request_id=%s method=%s path=%s status=%s duration_ms=%.1f",
        request_id,
        request.method,
        request.url.path,
        response.status_code,
        (time.perf_counter() - started) * 1000,
    )


async def observability_middleware(request: Request, call_next):
    token, request_id, started = begin_request(request)
    try:
        response = await call_next(request)
    except Exception:
        logger.exception(
            "unhandled_error request_id=%s method=%s path=%s duration_ms=%.1f",
            request_id,
            request.method,
            request.url.path,
            (time.perf_counter() - started) * 1000,
        )
        raise
    finally:
        REQUEST_ID.reset(token)
    finish_request(request, response, request_id, started)
    return response


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings or Settings.from_env()
    container = Container(resolved)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        if not container.executor.drain(timeout=30.0):
            logger.warning("后台任务在关闭超时后仍未完成，实例锁即将释放")
        container.close()

    app = FastAPI(
        title="文档格式转换器",
        version="0.1.0",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    app.state.container = container
    app.include_router(router, prefix="/api")
    app.middleware("http")(observability_middleware)

    handler = _domain_error_handler()
    for error_type in _domain_error_types() | {DomainError}:
        app.add_exception_handler(error_type, handler)

    if resolved.web_dir.is_dir():
        app.mount("/static", StaticFiles(directory=resolved.web_dir), name="static")

        @app.get("/", include_in_schema=False)
        def index() -> FileResponse:
            return FileResponse(resolved.web_dir / "index.html")

    return app
