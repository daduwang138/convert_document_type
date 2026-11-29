from __future__ import annotations

import logging
import sys
import threading
import webbrowser

import uvicorn

from convert_tool.config.settings import Settings
from convert_tool.infrastructure.concurrency import InstanceAlreadyRunningError
from convert_tool.infrastructure.observability import configure_logging, current_log_file
from convert_tool.interfaces.http.app import create_app

logger = logging.getLogger("convert_tool.main")


def _display_host(host: str) -> str:
    return "127.0.0.1" if host in ("", "0.0.0.0", "::") else host


def main() -> None:
    configure_logging()
    try:
        settings = Settings.from_env()
    except ValueError as error:
        print(f"配置错误：{error}", file=sys.stderr)
        raise SystemExit(1) from error
    logger.info(
        "startup host=%s port=%s storage=%s web_dir=%s task_store=%s "
        "concurrency=%s log_file=%s python=%s frozen=%s",
        settings.host,
        settings.port,
        settings.storage_dir,
        settings.web_dir,
        settings.task_store,
        settings.max_concurrent_batches,
        current_log_file() or "-",
        sys.version.split()[0],
        getattr(sys, "frozen", False),
    )
    try:
        app = create_app(settings)
    except InstanceAlreadyRunningError as error:
        logger.error("startup_failed code=instance_already_running error=%s", error)
        print("启动失败：已有实例正在运行（instance_already_running）", file=sys.stderr)
        raise SystemExit(1) from error
    if settings.open_browser:
        url = f"http://{_display_host(settings.host)}:{settings.port}/"
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    try:
        uvicorn.run(app, host=settings.host, port=settings.port, log_level="info")
    finally:
        logger.info("service_exit")


if __name__ == "__main__":
    main()
