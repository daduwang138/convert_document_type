from __future__ import annotations

import logging
import os
import socket
import sys
import threading
import webbrowser
from dataclasses import replace
from pathlib import Path

import uvicorn

from convert_tool.config.settings import Settings
from convert_tool.infrastructure.concurrency import InstanceAlreadyRunningError
from convert_tool.infrastructure.observability import configure_logging, current_log_file
from convert_tool.interfaces.http.app import create_app

logger = logging.getLogger("convert_tool.main")
PORT_PROBE_ATTEMPTS = 10


def _display_host(host: str) -> str:
    return "127.0.0.1" if host in ("", "0.0.0.0", "::") else host


def _bundle_root() -> Path:
    """打包产物以 exe 所在目录为根；源码运行以项目根为根。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _settings() -> Settings:
    """打包后把 storage/web 固定到 exe 同级的外部目录，便于更新与持久化。"""
    settings = Settings.from_env()
    if not getattr(sys, "frozen", False):
        return settings
    root = _bundle_root()
    if "CONVERT_STORAGE_DIR" not in os.environ:
        settings = replace(settings, storage_dir=(root / "storage").resolve())
    if "CONVERT_WEB_DIR" not in os.environ:
        settings = replace(settings, web_dir=(root / "web").resolve())
    return settings


def _port_available(host: str, port: int) -> bool:
    probe_host = _display_host(host)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((probe_host, port))
        except OSError:
            return False
    return True


def _choose_port(host: str, preferred: int, attempts: int = PORT_PROBE_ATTEMPTS) -> int:
    """端口被占用时顺延，避免用户双击 exe 后只看到一栈追踪。"""
    last = preferred + attempts - 1
    for port in range(preferred, last + 1):
        if _port_available(host, port):
            return port
    raise SystemExit(f"端口 {preferred}-{last} 均被占用，请设置 CONVERT_PORT 指定其它端口")


def _write_pid(settings: Settings) -> Path:
    settings.storage_dir.mkdir(parents=True, exist_ok=True)
    path = settings.storage_dir / "server.pid"
    path.write_text(str(os.getpid()), encoding="utf-8")
    return path


def main() -> None:
    configure_logging()
    try:
        settings = _settings()
    except ValueError as error:
        print(f"配置错误：{error}", file=sys.stderr)
        raise SystemExit(1) from error
    port = _choose_port(settings.host, settings.port)
    if port != settings.port:
        settings = replace(settings, port=port)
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

    pid_path = _write_pid(settings)
    if settings.open_browser:
        url = f"http://{_display_host(settings.host)}:{settings.port}/"
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    print(f"服务已启动：http://{_display_host(settings.host)}:{settings.port}/")
    print("关闭此窗口或运行 stop.bat 即可停止服务。")
    try:
        uvicorn.run(app, host=settings.host, port=settings.port, log_level="info")
    finally:
        pid_path.unlink(missing_ok=True)
        logger.info("service_exit")


if __name__ == "__main__":
    main()
