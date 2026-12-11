"""桌面版入口：原生窗口 + 进程内 API（不开端口）。

与 `main.py`（浏览器版）并存。桌面版**不**启动 HTTP 服务：前端通过
``window.pywebview.api.request()`` 直接调到 Python，Python 在专用事件循环线程上
驱动 ASGI 应用。这样不走本机 TCP 回环——未签名 exe 的回环在许多电脑上会被
防火墙/终端管控静默拦截，导致白屏、服务起不来；进程内调用在任何电脑上双击即用。

用法：`py -3.12 desktop.py`；打包后由 exe 调用 `main()`。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import threading
import time
import traceback
from pathlib import Path

from starlette.types import ASGIApp

from convert_tool.config.settings import Settings
from convert_tool.infrastructure.concurrency import InstanceAlreadyRunningError
from convert_tool.infrastructure.observability import configure_logging, current_log_file
from convert_tool.interfaces.http.app import create_app

logger = logging.getLogger("convert_tool.desktop")

_DIAG_LOCK = threading.Lock()


def _configure_bundle_paths() -> None:
    """打包成 exe 后，把 web/ 与 storage/ 定位到 exe 所在目录。"""
    if not getattr(sys, "frozen", False):
        return
    root = Path(sys.executable).resolve().parent
    # PyInstaller 6.x 的 onedir 把 datas 放进 _internal/，旧版本放 exe 同级。
    web = root / "web"
    if not (web / "desktop.html").is_file():
        internal_web = root / "_internal" / "web"
        if (internal_web / "desktop.html").is_file():
            web = internal_web
    os.environ.setdefault("CONVERT_WEB_DIR", str(web))
    os.environ.setdefault("CONVERT_STORAGE_DIR", str(root / "storage"))


def _ensure_standard_streams() -> None:
    """窗口模式（PyInstaller --windowed）下 sys.stdout/stderr 是 None。

    logging 与 print 会往 None 写，直接崩在启动阶段，因此先补一个可写的占位流。
    """
    for name in ("stdout", "stderr"):
        if getattr(sys, name, None) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))


def _desktop_page_html() -> str:
    """桌面页面内容：打包版读 exe 同级的 web/desktop.html，源码版读项目 web/。

    不用 url= 走 http://127.0.0.1（未签名 exe 的本机回环常被拦截），也不用 file://
    （pywebview 在 file:// 协议下不注入 js_api，前端拿不到 bridge）。以 html= 方式
    加载时 pywebview 会走内部通道注入 bridge，且不依赖任何网络。
    脚本引用改写为内联：file:// 下相对脚本加载不稳定，直接把三个 JS 文件嵌进页面。
    desktop.js 依赖 core.js（window.ConvertCore），core.js 缺失会导致整段脚本抛异常、
    事件监听器全部不绑定——页面有界面但完全无响应，拖放被 WebView2 透传给系统浏览器。
    """
    web_dir = Path(os.environ.get("CONVERT_WEB_DIR") or (Path(__file__).resolve().parent / "web"))
    html = (web_dir / "desktop.html").read_text(encoding="utf-8")
    for script in ("operation-fields.js", "core.js", "desktop.js"):
        tag_start = html.find(f'<script src="{script}')
        if tag_start < 0:
            continue
        tag_end = html.find("></script>", tag_start)
        if tag_end < 0:
            continue
        tag_end += len("></script>")
        body = (web_dir / script).read_text(encoding="utf-8")
        html = html[:tag_start] + f"<script>\n{body}\n</script>" + html[tag_end:]
    return html


class _LoopbackFreeProactorLoop(asyncio.ProactorEventLoop):
    """去掉 asyncio 自管道（self-pipe）的 Proactor 事件循环。

    标准 ``ProactorEventLoop`` 初始化时调用 ``socket.socketpair()``，而 Windows 上它是用
    127.0.0.1 TCP 回环模拟的（bind/connect/accept）。未签名 exe 的回环在部分电脑上会被
    终端管控静默拦截，表现为 ``new_event_loop()`` 永久卡死。自管道的唯一作用是跨线程
    唤醒事件循环（``call_soon_threadsafe`` → ``_write_to_self``）；这里改为直接向 IOCP
    投递一个空完成包，同样能把 ``GetQueuedCompletionStatus`` 从阻塞中叫醒，且不碰网络。
    投递时带一个固定的 Overlapped 地址：``_overlapped`` 对 NULL overlapped 的包会抛
    OSError，而带地址的包会被 ``IocpProactor._poll`` 当作"未知完成项"静默跳过。
    """

    def __init__(self) -> None:
        import _overlapped

        self._wake_addr = _overlapped.Overlapped().address
        super().__init__()

    def _make_self_pipe(self) -> None:
        self._ssock = None
        self._csock = None
        self._internal_fds += 1  # type: ignore[attr-defined]

    def _loop_self_reading(self, f=None) -> None:
        return

    def _close_self_pipe(self) -> None:
        self._ssock = None
        self._csock = None
        self._internal_fds -= 1  # type: ignore[attr-defined]

    def _write_to_self(self) -> None:
        import _overlapped

        iocp = getattr(self._proactor, "_iocp", None)  # type: ignore[attr-defined]
        if iocp is not None:
            _overlapped.PostQueuedCompletionStatus(iocp, 0, 0, self._wake_addr)


class _AsgiRunner:
    """在独立事件循环线程上驱动 ASGI 应用。

    不用 ``TestClient``：它在调用线程里用 anyio portal 新建事件循环，在 pywebview 的 GUI
    线程下会和消息泵互相等待。这里改为常驻一条事件循环线程（``_LoopbackFreeProactorLoop``），
    所有 ASGI 调用 ``run_coroutine_threadsafe`` 提交过去，与 GUI 线程彻底解耦。
    事件循环在它自己的线程里创建：主线程创建会触发 ``signal.set_wakeup_fd``，依赖自管道。
    """

    _LOOP_READY_TIMEOUT = 10.0

    def __init__(self, app: ASGIApp) -> None:
        import httpx

        self._ready = threading.Event()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread = threading.Thread(target=self._run_loop, name="desktop-asgi", daemon=True)
        self._thread.start()
        loop = self._loop_after_ready()
        self._client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://asgi"
        )
        logger.info("asgi_runner_ready loop=%s", type(loop).__name__)

    def _loop_after_ready(self) -> asyncio.AbstractEventLoop:
        """等事件循环线程就绪并返回它（构造完成后 ``_loop`` 必非 None）。"""
        if not self._ready.wait(self._LOOP_READY_TIMEOUT) or self._loop is None:
            raise RuntimeError("桌面事件循环线程未能启动")
        return self._loop

    def _run_loop(self) -> None:
        loop = _LoopbackFreeProactorLoop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        self._ready.set()
        try:
            loop.run_forever()
        finally:
            asyncio.set_event_loop(None)

    def request(self, method: str, path: str, content: bytes | None, headers: dict[str, str]):
        future = asyncio.run_coroutine_threadsafe(
            self._client.request(method, path, content=content, headers=headers),
            self._loop_after_ready(),
        )
        return future.result(timeout=300)

    def close(self) -> None:
        async def _aclose() -> None:
            await self._client.aclose()

        loop = self._loop_after_ready()
        try:
            asyncio.run_coroutine_threadsafe(_aclose(), loop).result(timeout=5)
        except Exception:  # noqa: BLE001 - 关闭阶段尽力而为
            pass
        loop.call_soon_threadsafe(loop.stop)


class DesktopBridge:
    """暴露给前端的全部能力：进程内 API 调用 + 原生保存。

    前端通过 ``window.pywebview.api.request(method, path, bodyB64, contentType)`` 调用；
    Python 经 ``_AsgiRunner`` 在专用线程上驱动 ASGI 应用，不开端口、不走网络栈。

    WebView2 不处理浏览器式下载（`<a download>` / blob 都不触发），所以下载也由 Python
    侧弹原生「另存为」对话框写文件。
    """

    def __init__(self, app: ASGIApp, storage_dir: Path) -> None:
        self._runner = _AsgiRunner(app)
        self._storage_dir = storage_dir

    # ---- 进程内 API：替代 fetch()，不开端口 ----
    def request(
        self, method: str, path: str, body: str | None = None, content_type: str | None = None
    ) -> dict:
        """前端统一入口。body 为 base64（二进制安全），返回 JSON 给前端。"""
        import base64

        try:
            data = base64.b64decode(body) if body is not None else None
            headers = {"Content-Type": content_type} if content_type else {}
            response = self._runner.request(method, path, data, headers)
            payload: dict = {"status": response.status_code, "headers": dict(response.headers)}
            if "application/json" in response.headers.get("content-type", ""):
                payload["json"] = response.json()
            else:
                payload["b64"] = base64.b64encode(response.content).decode("ascii")
            return payload
        except Exception as error:
            logger.error("desktop_request_failed method=%s path=%s detail=%s", method, path, error)
            return {"status": 500, "error": str(error)}

    def diag(self, message: str) -> dict:
        """前端启动自检落盘：窗口模式看不到 console，出问题时靠它定位。"""
        try:
            with _DIAG_LOCK:
                target = self._storage_dir / "startup-diag.log"
                target.parent.mkdir(parents=True, exist_ok=True)
                with open(target, "a", encoding="utf-8") as handle:
                    handle.write(f"{time.strftime('%H:%M:%S')} {message}\n")
            return {"ok": True}
        except OSError as error:
            return {"ok": False, "error": str(error)}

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

    def _get(self, path: str):
        return self._runner.request("GET", path, None, {})

    def _save_response(self, response, filename: str) -> dict:
        target = self._ask_path(filename)
        if not target:
            return {"ok": False, "cancelled": True}
        Path(target).write_bytes(response.content)
        return {"ok": True, "path": target}

    def save_task(self, task_id: str, filename: str = "result.bin") -> dict:
        try:
            return self._save_response(self._get(f"/api/tasks/{task_id}/result"), filename)
        except Exception as error:  # 前端要拿到可读原因，不能静默
            logger.error("desktop_save_task_failed task=%s detail=%s", task_id, error)
            return {"ok": False, "error": str(error)}

    def save_archive(self, task_ids: list[str], filename: str = "results.zip") -> dict:
        try:
            if not task_ids:
                return {"ok": False, "error": "没有可打包的结果"}
            response = self._runner.request(
                "POST",
                "/api/tasks/archive",
                json.dumps({"task_ids": list(task_ids)}).encode("utf-8"),
                {"Content-Type": "application/json"},
            )
            return self._save_response(response, filename)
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


def _report_gui_failure(error: BaseException) -> None:
    """窗口模式没有控制台：GUI 失败（缺 pywebview / WebView2 等）必须留痕。"""
    message = f"桌面窗口启动失败：{type(error).__name__}: {error}"
    print(message, file=sys.stderr)
    logger.error("desktop_gui_failed detail=%s", error)
    _write_error_log(message, error)


def main() -> None:
    _ensure_standard_streams()
    _configure_bundle_paths()
    configure_logging()
    try:
        settings = Settings.from_env()
    except ValueError as error:
        print(f"配置错误：{error}", file=sys.stderr)
        raise SystemExit(1) from error
    logger.info(
        "desktop_startup storage=%s log_file=%s frozen=%s mode=in-process",
        settings.storage_dir,
        current_log_file() or "-",
        getattr(sys, "frozen", False),
    )
    try:
        app = create_app(settings)
    except InstanceAlreadyRunningError as error:
        print("已有实例正在启动，请稍后重试", file=sys.stderr)
        logger.error("desktop_instance_conflict")
        raise SystemExit(1) from error

    bridge = DesktopBridge(app, settings.storage_dir)
    try:
        import webview  # 延迟导入：浏览器版无需安装 pywebview

        logger.info("desktop_webview_imported")
        window = webview.create_window(
            "文档格式转换器",
            html=_desktop_page_html(),
            width=1180,
            height=760,
            min_size=(980, 620),
            js_api=bridge,
        )
        logger.info("desktop_window_created")
        try:
            webview.start()
        finally:
            del window  # 显式释放窗口引用（pywebview 在 start() 内持有实际句柄）
    except Exception as error:
        _report_gui_failure(error)
        raise SystemExit(1) from error
    finally:
        bridge._runner.close()
        logger.info("desktop_exit")


if __name__ == "__main__":
    main()
