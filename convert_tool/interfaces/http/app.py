from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from convert_tool.config.settings import Settings
from convert_tool.domain.exceptions import (
    DomainError,
    TaskNotFoundError,
    UnsupportedConversionError,
    UnsupportedFormatError,
)

from .container import Container
from .routers import router


def _handler(status_code: int):
    def handle(request: Request, error: Exception) -> JSONResponse:
        return JSONResponse(status_code=status_code, content={"detail": str(error)})

    return handle


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings or Settings.from_env()
    app = FastAPI(
        title="文档格式转换器",
        version="0.1.0",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    app.state.container = Container(resolved)
    app.include_router(router, prefix="/api")

    for error_type, status_code in (
        (TaskNotFoundError, 404),
        (UnsupportedFormatError, 400),
        (UnsupportedConversionError, 400),
        (DomainError, 400),
    ):
        app.add_exception_handler(error_type, _handler(status_code))

    if resolved.web_dir.is_dir():
        app.mount("/static", StaticFiles(directory=resolved.web_dir), name="static")

        @app.get("/", include_in_schema=False)
        def index() -> FileResponse:
            return FileResponse(resolved.web_dir / "index.html")

    return app
