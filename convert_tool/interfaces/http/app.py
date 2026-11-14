from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from convert_tool.config.settings import Settings
from convert_tool.domain.exceptions import (
    ConversionError,
    DomainError,
    InvalidOperationInputError,
    OcrUnavailableError,
    StorageError,
    TaskNotFoundError,
    UnsupportedConversionError,
    UnsupportedFormatError,
    UnsupportedOperationError,
)

from .container import Container
from .routers import router

logger = logging.getLogger(__name__)


def _client_error_handler(status_code: int):
    def handle(request: Request, error: Exception) -> JSONResponse:
        return JSONResponse(status_code=status_code, content={"detail": str(error)})

    return handle


def _server_error_handler(status_code: int):
    def handle(request: Request, error: Exception) -> JSONResponse:
        logger.error("服务端处理失败 %s %s: %s", request.method, request.url.path, error)
        return JSONResponse(
            status_code=status_code,
            content={"detail": "服务内部错误，请查看服务端日志"},
        )

    return handle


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

    app.add_exception_handler(StorageError, _server_error_handler(500))
    app.add_exception_handler(ConversionError, _server_error_handler(500))
    for error_type, status_code in (
        (TaskNotFoundError, 404),
        (UnsupportedFormatError, 400),
        (UnsupportedConversionError, 400),
        (UnsupportedOperationError, 400),
        (InvalidOperationInputError, 400),
        (OcrUnavailableError, 400),
        (DomainError, 400),
    ):
        app.add_exception_handler(error_type, _client_error_handler(status_code))

    if resolved.web_dir.is_dir():
        app.mount("/static", StaticFiles(directory=resolved.web_dir), name="static")

        @app.get("/", include_in_schema=False)
        def index() -> FileResponse:
            return FileResponse(resolved.web_dir / "index.html")

    return app
