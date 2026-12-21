from __future__ import annotations

import logging
import os
import socket
import sys
import threading
import time
import urllib.request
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


def _patch_frozen_socketpair() -> None:
    """冻结版用 UDP 对替掉 asyncio 自管道的 TCP socketpair。

    Windows 上 `socket.socketpair()` 走 AF_INET fallback：进程内 listen + connect +
    accept。在某些打包/安全软件环境下这个回环 accept 会挂住，导致 uvicorn 在创建
    事件循环时就卡死（端口永远不绑定）。UDP 两端 connect 后就是全双工通道，语义
    满足 asyncio 自管道需求，不经过 listen/accept。
    """
    if not getattr(sys, "frozen", False) or os.name != "nt":
        return

    def udp_socketpair():
        left = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        right = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            left.bind(("127.0.0.1", 0))
            right.bind(("127.0.0.1", 0))
            left.connect(right.getsockname())
            right.connect(left.getsockname())
        except Exception:
            left.close()
            right.close()
            raise
        return left, right

    socket.socketpair = udp_socketpair  # type: ignore[assignment]


def _probe_host(host: str) -> str:
    """端口探测必须用 IP，不能走 DNS（localhost 可能解析到 IPv6）。"""
    return "127.0.0.1" if host in ("", "0.0.0.0", "::") else host


def _display_host(host: str) -> str:
    # 浏览器访问本机时用 localhost：Chrome/Edge 对 localhost 有内置代理例外，
    # 而对 127.* 是否绕过代理取决于用户配置（本机代理就拦了 127.0.0.1）。
    return "localhost" if host in ("", "0.0.0.0", "::", "127.0.0.1") else host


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
    probe_host = _probe_host(host)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        # Windows 下 SO_REUSEADDR 允许绑定到已被占用的端口，探测会误判为可用；
        # 仅在 POSIX 上设置（避开 TIME_WAIT），Windows 用默认独占语义。
        if os.name != "nt":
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


def _open_browser(url: str) -> None:
    """用系统默认浏览器打开页面。

    不写死 Edge/Chrome：分发的电脑上不一定装了 Chrome，写死还会无视用户自己设的
    默认浏览器。地址用 localhost，Chrome/Edge 对它都有内置代理例外。默认浏览器
    没接住（极少见）时才退回直启。
    """
    try:
        if webbrowser.open(url):
            return
    except (OSError, webbrowser.Error):
        pass
    _open_browser_direct(url)


def _open_browser_direct(url: str) -> None:
    """退路：直接拉起 Edge/Chrome 新实例并禁用代理，绕开本机代理拦回环。"""
    if os.name != "nt":
        webbrowser.open(url)
        return
    import subprocess

    roots = [
        os.environ.get("LOCALAPPDATA", ""),
        os.environ.get("PROGRAMFILES", ""),
        os.environ.get("PROGRAMFILES(X86)", ""),
    ]
    candidates = [
        Path(root) / relative
        for root in roots
        if root
        for relative in (
            "Microsoft/Edge/Application/msedge.exe",
            "Google/Chrome/Application/chrome.exe",
        )
    ]
    browser = next((path for path in candidates if path.is_file()), None)
    if browser is None:
        return
    # 独立 user-data-dir 才会真正新开进程并应用 --no-proxy-server；
    # 否则只是给已运行的浏览器发 URL，命令行参数会被忽略。
    profile = Path(os.environ.get("TEMP", ".")) / "convert-tool-browser"
    try:
        subprocess.Popen(
            [
                str(browser),
                "--no-proxy-server",
                f"--user-data-dir={profile}",
                "--no-first-run",
                "--new-window",
                url,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        pass


def _open_browser_when_ready(url: str, timeout: float = 40.0) -> None:
    """等 /api/health 真能响应再开浏览器，避免启动瞬间的 ERR_CONNECTION_REFUSED。

    urllib 在 Windows 上会读取系统代理；`ProxyOverride` 里的 `127.*` 通配不一定
    被识别，健康检查会被发到代理而非本机。这里显式禁用代理，只探测本机服务。
    """
    health = f"{url.rstrip('/')}/api/health"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with opener.open(health, timeout=0.5) as response:
                if response.status == 200:
                    _open_browser(url)
                    return
        except Exception:
            pass
        time.sleep(0.2)
    # 健康检查可能被本机代理策略误判。用纯 TCP 连接复核：端口真的在监听才开浏览器，
    # 否则只打印诊断信息，避免把用户带到必然显示「连不上」的错误页。
    from urllib.parse import urlparse

    parsed = urlparse(url)
    port = parsed.port or 80
    if _port_listening(port):
        logger.warning("browser_open_fallback reason=health_check_timeout url=%s", url)
        print(
            f"服务已占用端口 {port}，但本机健康检查超时；可能是防火墙拦截回环。\n"
            "仍在打开浏览器；若页面连不上，请按上面的防火墙提示放行本程序后重启。",
            file=sys.stderr,
        )
        _open_browser(url)
    else:
        logger.error("browser_not_opened reason=service_not_listening url=%s", url)
        print(
            f"服务未能监听端口 {port}，请查看控制台错误或换一个端口后重试。",
            file=sys.stderr,
        )


def _port_listening(port: int) -> bool:
    """判断端口是否已有进程监听；仅用于启动后的浏览器打开决策。

    注意：被防火墙拦截时 connect 会超时而不是被拒，此时端口其实在监听。
    因此超时也算「在监听」，只有被明确拒绝（未监听）才判定为未监听。

    这里必须用 `create_connection`：给裸 socket 设 timeout 后 `connect_ex()`
    会立即返回 WSAEWOULDBLOCK(10035)，而不是等到超时码。旧实现把 10035
    误判为「未监听」，打出 `service_not_listening` 的假诊断。
    """
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except TimeoutError:
        # SYN 被防火墙丢弃：端口在监听，只是本机回环被拦。
        return True
    except ConnectionRefusedError:
        return False
    except OSError as error:
        # 显式拒绝（10061）才是真没监听；其余保守认为端口已起来。
        return getattr(error, "winerror", None) not in (10061, 10065)


def _ensure_firewall_rule() -> bool:
    """Windows 防火墙默认阻止入站，本机服务需要放行，否则浏览器连不上。

    没有放行规则时，回环 SYN 会被丢弃：浏览器报 ERR_CONNECTION_TIMED_OUT，
    exe 自己的健康检查也连不上自己。首次运行会弹一次 UAC 添加规则——UAC 是
    异步弹窗，这里等待规则真正落地再返回，避免浏览器比规则先到。

    调用方必须放到后台线程：UAC 弹窗没人点时会一直挂着，不能挡住服务监听。
    `CONVERT_FIREWALL=0` 可整段跳过（便携/离线场景或自动化测试）。
    """
    if os.name != "nt" or not getattr(sys, "frozen", False):
        return True
    if os.environ.get("CONVERT_FIREWALL", "1").strip().lower() in {"0", "false", "no", "off"}:
        logger.info("firewall_rule_skipped reason=CONVERT_FIREWALL")
        return True
    from convert_tool.infrastructure.firewall import ensure_firewall_rule

    try:
        allowed = ensure_firewall_rule(Path(sys.executable), wait_seconds=30.0)
    except Exception:  # noqa: BLE001
        logger.warning("firewall_rule_failed", exc_info=True)
        return False
    if allowed:
        logger.info("firewall_rule_ready")
    else:
        from convert_tool.infrastructure.firewall import manual_hint

        hint = manual_hint(Path(sys.executable))
        logger.warning("firewall_rule_pending reason=uac_declined_or_denied hint=%s", hint)
        print(
            "提示：Windows 防火墙未放行本程序，浏览器可能无法打开本机页面。\n"
            f"{hint}\n"
            "（放行后重新启动本程序即可）",
            file=sys.stderr,
        )
    return allowed


def _log_dir_for(settings: Settings) -> Path | None:
    """日志目录跟随 storage：冻结版 storage 在 exe 同级，不能落在 _internal 里。

    默认的 `log_directory()` 以代码位置推导项目根，打包后指向 `_internal/`，
    而每次重新打包都会清空该目录，日志等于随包丢弃。显式设置 CONVERT_LOG_DIR
    时返回 None，让默认解析尊重用户配置。
    """
    if os.environ.get("CONVERT_LOG_DIR", "").strip():
        return None
    return settings.storage_dir / "logs"


def main() -> None:
    _patch_frozen_socketpair()
    try:
        settings = _settings()
    except ValueError as error:
        configure_logging()
        print(f"配置错误：{error}", file=sys.stderr)
        raise SystemExit(1) from error
    configure_logging(log_dir=_log_dir_for(settings))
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
    # 防火墙放行放到后台：UAC 是异步弹窗，用户不点就会一直挂着。
    # 绝不能让它挡住 uvicorn 监听——否则后端起不来，界面只会显示「连不上」。
    threading.Thread(target=_ensure_firewall_rule, daemon=True).start()
    if settings.open_browser:
        url = f"http://{_display_host(settings.host)}:{settings.port}/"
        threading.Thread(target=_open_browser_when_ready, args=(url,), daemon=True).start()
    print(f"服务已启动：http://{_display_host(settings.host)}:{settings.port}/")
    print("关闭此窗口或运行 stop.bat 即可停止服务。")
    try:
        uvicorn.run(app, host=settings.host, port=settings.port, log_level="info")
    finally:
        pid_path.unlink(missing_ok=True)
        logger.info("service_exit")


if __name__ == "__main__":
    main()
