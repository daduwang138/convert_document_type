from __future__ import annotations

import contextvars
import json
import logging
import sys
import uuid
from datetime import UTC, datetime
from typing import Any

REQUEST_ID: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="")


def new_request_id() -> str:
    return uuid.uuid4().hex[:16]


def current_request_id() -> str:
    return REQUEST_ID.get() or new_request_id()


class JsonLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": REQUEST_ID.get() or "-",
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        for key in (
            "request_id",
            "method",
            "path",
            "status",
            "code",
            "duration_ms",
            "error_detail",
            "task_id",
            "stage",
        ):
            if hasattr(record, key):
                payload[key] = getattr(record, key)
        return json.dumps(payload, ensure_ascii=False)


class CurrentStderrHandler(logging.StreamHandler):
    """每次输出都指向当前 sys.stderr，避免测试捕获切换后写入已关闭的流。"""

    def __init__(self) -> None:
        super().__init__(stream=sys.stderr)

    def emit(self, record: logging.LogRecord) -> None:
        self.stream = sys.stderr
        super().emit(record)


def configure_logging(level: int = logging.INFO) -> None:
    project_logger = logging.getLogger("convert_tool")
    if getattr(project_logger, "_convert_configured", False):
        if project_logger.level != level:
            project_logger.setLevel(level)
        return
    handler = CurrentStderrHandler()
    handler.setFormatter(JsonLogFormatter())
    project_logger.addHandler(handler)
    project_logger.setLevel(level)
    project_logger.propagate = False
    project_logger._convert_configured = True  # type: ignore[attr-defined]
