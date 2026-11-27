from __future__ import annotations

import contextvars
import json
import logging
import os
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REQUEST_ID: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="")

LOG_FILE_PREFIX = "app"
DEFAULT_LOG_LEVEL = "INFO"
DEFAULT_LOG_KEEP = 30
_DISABLED_VALUES = ("0", "false", "off", "no")

_log_file: Path | None = None


def new_request_id() -> str:
    return uuid.uuid4().hex[:16]


def current_request_id() -> str:
    return REQUEST_ID.get() or new_request_id()


def current_log_file() -> Path | None:
    """本次进程实际写入的日志文件；未启用文件日志时为 None。"""
    return _log_file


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


def resolve_level(value: str | int | None = None) -> int:
    """把 CONVERT_LOG_LEVEL（info/debug/...）解析成 logging 级别，非法值退回 INFO。"""
    if isinstance(value, int):
        return value
    raw = (
        value if value is not None else os.environ.get("CONVERT_LOG_LEVEL", DEFAULT_LOG_LEVEL)
    ).strip()
    level = getattr(logging, raw.upper(), None)
    return level if isinstance(level, int) else logging.INFO


def log_directory() -> Path:
    """日志目录：CONVERT_LOG_DIR > CONVERT_STORAGE_DIR/logs > <项目根>/storage/logs。"""
    explicit = os.environ.get("CONVERT_LOG_DIR", "").strip()
    if explicit:
        return Path(explicit)
    storage = os.environ.get("CONVERT_STORAGE_DIR", "").strip()
    base = Path(storage) if storage else Path(__file__).resolve().parents[2] / "storage"
    return base / "logs"


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _file_enabled(explicit: bool | None) -> bool:
    if explicit is not None:
        return explicit
    if os.environ.get("CONVERT_LOG_FILE", "1").strip().lower() in _DISABLED_VALUES:
        return False
    # 测试进程默认不落文件，避免每次跑用例都在仓库里堆日志。
    return "pytest" not in sys.modules


def _unique_log_path(directory: Path) -> Path:
    """按启动时间命名；同一秒内多次启动时追加序号，保证一次启动一个文件。"""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    base = f"{LOG_FILE_PREFIX}-{stamp}-{os.getpid()}"
    path = directory / f"{base}.log"
    index = 1
    while path.exists():
        path = directory / f"{base}-{index}.log"
        index += 1
    return path


def _prune_logs(directory: Path, keep: int) -> int:
    """只保留最近 keep 个日志文件，keep<=0 表示不清理。"""
    if keep <= 0:
        return 0
    try:
        files = sorted(
            directory.glob(f"{LOG_FILE_PREFIX}-*.log"),
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )
    except OSError:
        return 0
    removed = 0
    for path in files[keep:]:
        try:
            path.unlink()
            removed += 1
        except OSError:
            continue
    return removed


def configure_logging(
    level: str | int | None = None,
    log_dir: Path | str | None = None,
    enable_file: bool | None = None,
    keep: int | None = None,
) -> Path | None:
    """配置项目日志：始终输出到 stderr，默认同时写一份按启动时间命名的文件。

    幂等：重复调用只更新级别并返回既有文件路径，不会为同一进程新建第二个文件。
    """
    global _log_file
    project_logger = logging.getLogger("convert_tool")
    resolved_level = resolve_level(level)
    if getattr(project_logger, "_convert_configured", False):
        project_logger.setLevel(resolved_level)
        return _log_file

    handler = CurrentStderrHandler()
    handler.setFormatter(JsonLogFormatter())
    project_logger.addHandler(handler)
    project_logger.setLevel(resolved_level)
    project_logger.propagate = False
    project_logger._convert_configured = True  # type: ignore[attr-defined]

    level_name = logging.getLevelName(resolved_level)
    if not _file_enabled(enable_file):
        project_logger.info("logging_ready level=%s file=-", level_name)
        return None

    directory = Path(log_dir) if log_dir is not None else log_directory()
    try:
        directory.mkdir(parents=True, exist_ok=True)
        path = _unique_log_path(directory)
        file_handler = logging.FileHandler(path, encoding="utf-8")
        file_handler.setFormatter(JsonLogFormatter())
        project_logger.addHandler(file_handler)
    except OSError as error:
        project_logger.warning("log_file_unavailable dir=%s error=%s", directory, error)
        return None

    _log_file = path
    pruned = _prune_logs(
        directory, keep if keep is not None else _env_int("CONVERT_LOG_KEEP", DEFAULT_LOG_KEEP)
    )
    project_logger.info("logging_ready level=%s file=%s pruned=%d", level_name, path, pruned)
    return path


def reset_logging() -> None:
    """移除全部 handler 并复位状态；供测试与重启场景使用。"""
    global _log_file
    project_logger = logging.getLogger("convert_tool")
    for handler in list(project_logger.handlers):
        project_logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:  # noqa: BLE001 - 关闭失败不应影响复位
            pass
    project_logger._convert_configured = False  # type: ignore[attr-defined]
    _log_file = None
