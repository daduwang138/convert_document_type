"""桌面版入口：原生窗口 + 内嵌本地服务。

与 `main.py`（浏览器版）并存：
- 已有服务在跑 → 直接开窗口指向它，不启动第二个进程（避开实例锁冲突）
- 没有服务 → 在本进程内启动 uvicorn，窗口关闭时优雅停止

用法：`py -3.12 desktop.py`；打包后由 exe 调用 `main()`。
"""

from __future__ import annotations

import json
import logging
import os
import socket
import sys
import threading
import time
import traceback
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

import uvicorn

from convert_tool.config.settings import Settings
from convert_tool.infrastructure.concurrency import InstanceAlreadyRunningError
from convert_tool.infrastructure.observability import configure_logging, current_log_file
from convert_tool.interfaces.http.app import create_app

logger = logging.getLogger("convert_tool.desktop")


def _port_open(host: str, port: int, timeout: float = 0.3) -> bool:
    probe_host = "127.0.0.1" if host in ("", "0.0.0.0", "::") else host
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(timeout)
        return sock.connect_ex((probe_host, port)) == 0


STARTUP_TIMEOUT = float(os.environ.get("CONVERT_STARTUP_TIMEOUT", "60"))


def _wait_ready(host: str, port: int, timeout: float | None = None) -> bool:
    timeout = STARTUP_TIMEOUT if timeout is None else timeout
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _port_open(host, port):
            return True
        time.sleep(0.1)
    return False


def _configure_bundle_paths() -> None:
    """打包成 exe 后，把 web/ 与 storage/ 定位到 exe 所在目录。"""
    if not getattr(sys, "frozen", False):
        return
    root = Path(sys.executable).resolve().parent
    os.environ.setdefault("CONVERT_WEB_DIR", str(root / "web"))
    os.environ.setdefault("CONVERT_STORAGE_DIR", str(root / "storage"))


def _serve(server: uvicorn.Server, failures: list[BaseException]) -> None:
    """在子线程内跑 uvicorn；异常要留痕，窗口模式没有控制台可看。"""
    try:
        server.run()
    except BaseException as error:  # 记录后由主线程统一报告
        failures.append(error)


def _our_service_ready(host: str, port: int) -> bool:
    """端口开着还不够：确认监听的是本服务（/api/health 形状），避免窗口指向无关进程。"""
    url = f"http://{host}:{port}/api/health"
    try:
        with urlopen(url, timeout=2) as response:
            payload = json.loads(response.read().decode("utf-8"))
        return isinstance(payload, dict) and "tasks" in payload
    except (OSError, ValueError):
        return False


def _wait_our_service(host: str, port: int, timeout: float = 5.0) -> bool:
    """给正在启动中的本实例留几秒就绪时间，超时仍不像本服务则判定端口被占用。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _our_service_ready(host, port):
            return True
        time.sleep(0.2)
    return False


class DesktopBridge:
    """暴露给前端的原生保存能力。

    WebView2 不处理浏览器式下载（`<a download>` / blob 都不触发），所以桌面版由 Python
    侧弹原生「另存为」对话框写文件，前端通过 `window.pywebview.api.*` 调用。
    """

    def __init__(self, base_url: str, token: str | None, storage_dir: Path) -> None:
        self._base_url = base_url.rstrip("/")
        self._token = token or ""
        self._storage_dir = storage_dir

    def _fetch(self, path: str, payload: dict | None = None) -> bytes:
        data = None
        headers: dict[str, str] = {}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = Request(f"{self._base_url}{path}", data=data, headers=headers)
        with urlopen(request, timeout=300) as response:
            return response.read()

    @staticmethod
    def _ask_path(filename: str) -> str | None:
        import webview  # 延迟导入：浏览器版不安装 pywebview

        window = webview.windows[0] if webview.windows else None
        if window is None:
            return None
        picked = window.create_file_dialog(webview.SAVE_DIALOG, save_filename=filename)
        if not picked:
            return None
        return picked[0] if isinstance(picked, (list, tuple)) else str(picked)

    def save_task(self, task_id: str, filename: str = "result.bin") -> dict:
        try:
            target = self._ask_path(filename or "result.bin")
            if not target:
                return {"ok": False, "cancelled": True}
            Path(target).write_bytes(self._fetch(f"/api/tasks/{task_id}/result"))
            return {"ok": True, "path": target}
        except Exception as error:  # 前端要拿到可读原因，不能静默
            logger.error("desktop_save_task_failed task=%s detail=%s", task_id, error)
            return {"ok": False, "error": str(error)}

    def save_archive(self, task_ids: list[str], filename: str = "results.zip") -> dict:
        try:
            if not task_ids:
                return {"ok": False, "error": "没有可打包的结果"}
            target = self._ask_path(filename or "results.zip")
            if not target:
                return {"ok": False, "cancelled": True}
            Path(target).write_bytes(
                self._fetch("/api/tasks/archive", {"task_ids": list(task_ids)})
            )
            return {"ok": True, "path": target}
        except Exception as error:
            logger.error("desktop_save_archive_failed detail=%s", error)
            return {"ok": False, "error": str(error)}

    def open_output_dir(self) -> dict:
        try:
            target = self._storage_dir / "output"
            target.mkdir(parents=True, exist_ok=True)
            os.startfile(str(target))  # noqa: S606 - Windows 桌面壳，打开资源管理器
            return {"ok": True, "path": str(target)}
        except Exception as error:
            return {"ok": False, "error": str(error)}


def _write_error_log(message: str, error: BaseException | None = None) -> None:
    log_path = Path(os.environ.get("CONVERT_STORAGE_DIR", "storage")) / "startup-error.log"
    body = [message, "", f"日志文件：{current_log_file() or '-'}"]
    if error is not None:
        body.append("".join(traceback.format_exception(error)))
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text("\n".join(body), encoding="utf-8")
    except OSError:
        pass


def _report_startup_failure(host: str, port: int, failures: list[BaseException]) -> None:
    """启动超时/失败时把原因写到 stderr、日志文件与 storage/startup-error.log。"""
    detail = (
        f"{type(failures[0]).__name__}: {failures[0]}"
        if failures
        else "服务线程未在超时时间内监听端口"
    )
    message = f"本地服务启动失败（{host}:{port}）：{detail}"
    print(message, file=sys.stderr)
    logger.error("desktop_startup_failed host=%s port=%s detail=%s", host, port, detail)
    _write_error_log(message, failures[0] if failures else None)


def _report_gui_failure(error: BaseException) -> None:
    """窗口模式没有控制台：GUI 失败（缺 pywebview / WebView2 等）必须留痕。"""
    message = f"桌面窗口启动失败：{type(error).__name__}: {error}"
    print(message, file=sys.stderr)
    logger.error("desktop_gui_failed detail=%s", error)
    _write_error_log(message, error)


def main() -> None:
    _configure_bundle_paths()
    configure_logging()
    try:
        settings = Settings.from_env()
    except ValueError as error:
        print(f"配置错误：{error}", file=sys.stderr)
        raise SystemExit(1) from error
    host = "127.0.0.1" if settings.host in ("", "0.0.0.0", "::") else settings.host
    url = f"http://{host}:{settings.port}/desktop"
    if settings.api_token:
        # 桌面窗口没有地址栏，token 必须随 URL 注入，否则前端全部 401。
        url = f"{url}?token={quote(settings.api_token)}"
    logger.info(
        "desktop_startup host=%s port=%s storage=%s log_file=%s timeout=%ss frozen=%s",
        settings.host,
        settings.port,
        settings.storage_dir,
        current_log_file() or "-",
        STARTUP_TIMEOUT,
        getattr(sys, "frozen", False),
    )

    server: uvicorn.Server | None = None
    worker: threading.Thread | None = None
    failures: list[BaseException] = []
    if _port_open(settings.host, settings.port):
        if not _wait_our_service(host, settings.port):
            message = f"端口 {settings.port} 被其他程序占用，请更换 CONVERT_PORT 后重试"
            print(message, file=sys.stderr)
            logger.error("desktop_port_foreign port=%s", settings.port)
            raise SystemExit(1)
    else:
        try:
            app = create_app(settings)
        except InstanceAlreadyRunningError as error:
            print("已有实例正在启动，请稍后重试", file=sys.stderr)
            raise SystemExit(1) from error
        config = uvicorn.Config(app, host=settings.host, port=settings.port, log_level="warning")
        server = uvicorn.Server(config)
        worker = threading.Thread(
            target=_serve, args=(server, failures), daemon=True, name="desktop-server"
        )
        worker.start()
        if not _wait_ready(settings.host, settings.port):
            _report_startup_failure(host, settings.port, failures)
            server.should_exit = True
            raise SystemExit(1)

    try:
        import webview  # 延迟导入：浏览器版无需安装 pywebview

        window = webview.create_window(
            "文档格式转换器",
            url,
            width=1180,
            height=760,
            min_size=(980, 620),
            js_api=DesktopBridge(f"http://{host}:{settings.port}", settings.api_token, settings.storage_dir),
        )
        try:
            webview.start()
        finally:
            del window  # 显式释放窗口引用（pywebview 在 start() 内持有实际句柄）
    except Exception as error:
        _report_gui_failure(error)
        raise SystemExit(1) from error
    finally:
        if server is not None:
            server.should_exit = True
        if worker is not None:
            worker.join(timeout=30.0)
        logger.info("desktop_exit")


if __name__ == "__main__":
    main()
