from __future__ import annotations

import logging
import sys
import threading
import webbrowser

import uvicorn

from convert_tool.config.settings import Settings
from convert_tool.infrastructure.concurrency import InstanceAlreadyRunningError
from convert_tool.infrastructure.observability import configure_logging
from convert_tool.interfaces.http.app import create_app

logger = logging.getLogger(__name__)


def _display_host(host: str) -> str:
    return "127.0.0.1" if host in ("", "0.0.0.0", "::") else host


def main() -> None:
    configure_logging()
    settings = Settings.from_env()
    try:
        app = create_app(settings)
    except InstanceAlreadyRunningError as error:
        logger.error("startup_failed code=instance_already_running error=%s", error)
        print("启动失败：已有实例正在运行（instance_already_running）", file=sys.stderr)
        raise SystemExit(1) from error
    if settings.open_browser:
        url = f"http://{_display_host(settings.host)}:{settings.port}/"
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=settings.host, port=settings.port, log_level="info")


if __name__ == "__main__":
    main()
