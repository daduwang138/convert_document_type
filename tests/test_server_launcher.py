"""浏览器模式启动器：打包路径、端口顺延与 PID 文件的契约。"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

import main
from convert_tool.config.settings import Settings


def test_bundle_root_uses_executable_dir_when_frozen(monkeypatch, tmp_path):
    bundle = tmp_path / "bundle"
    monkeypatch.setattr(main.sys, "frozen", True, raising=False)
    monkeypatch.setattr(main.sys, "executable", str(bundle / "server.exe"))
    assert main._bundle_root() == bundle.resolve()


def test_frozen_settings_point_to_external_dirs(monkeypatch, tmp_path):
    monkeypatch.delenv("CONVERT_STORAGE_DIR", raising=False)
    monkeypatch.delenv("CONVERT_WEB_DIR", raising=False)
    monkeypatch.setattr(main.sys, "frozen", True, raising=False)
    monkeypatch.setattr(main.sys, "executable", str(tmp_path / "bundle" / "server.exe"))

    settings = main._settings()

    assert settings.storage_dir == (tmp_path / "bundle" / "storage").resolve()
    assert settings.web_dir == (tmp_path / "bundle" / "web").resolve()


def test_choose_port_skips_busy_port(monkeypatch):
    seen: list[int] = []
    monkeypatch.setattr(
        main, "_port_available", lambda _host, port: not seen.append(port) and port != 8123
    )
    assert main._choose_port("127.0.0.1", 8123, 3) == 8124
    assert seen == [8123, 8124]


def test_choose_port_reports_exhaustion(monkeypatch):
    monkeypatch.setattr(main, "_port_available", lambda _host, _port: False)
    with pytest.raises(SystemExit, match="均被占用"):
        main._choose_port("127.0.0.1", 9000, 2)


def test_write_pid_uses_storage_dir(tmp_path):
    settings = Settings(storage_dir=tmp_path / "storage", web_dir=tmp_path / "web")
    path = main._write_pid(settings)
    assert path == settings.storage_dir / "server.pid"
    assert path.read_text(encoding="utf-8") == str(os.getpid())


def test_windows_launcher_and_packaged_instructions_are_current():
    from build_server import INSTRUCTIONS, START_BAT, STOP_BAT

    assert START_BAT.isascii()
    assert STOP_BAT.isascii()
    assert 'for %%F in ("*.exe")' in START_BAT
    assert "202 项能力（177 项格式转换 + 24 项文档操作 + 1 项 OCR）" in INSTRUCTIONS
    assert "页面顶部三个页签：格式转换 / 文档操作 / 能力中心" in INSTRUCTIONS
    assert "14 条 Office 高保真转换" in INSTRUCTIONS
    assert "打包版不含公式模型（pix2tex）" in INSTRUCTIONS
    assert "绿色免安装版" in INSTRUCTIONS
    assert "不需要安装" in INSTRUCTIONS
    assert "安装包" not in INSTRUCTIONS
    assert "文档解析" not in INSTRUCTIONS
    assert "understanding" not in INSTRUCTIONS
    assert "96 项能力，" not in INSTRUCTIONS
    assert "120 项能力（96" not in INSTRUCTIONS
    assert "144 项能力" not in INSTRUCTIONS


def test_browser_opens_after_health_ready(monkeypatch):
    calls: list[str] = []

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    class Opener:
        def open(self, url, timeout):
            calls.append(url)
            if len(calls) < 2:
                raise OSError("not ready")
            return Response()

    monkeypatch.setattr(main.urllib.request, "build_opener", lambda _handler: Opener())
    monkeypatch.setattr(main.time, "sleep", lambda _seconds: None)
    opened: list[str] = []
    monkeypatch.setattr(main, "_open_browser", opened.append)

    main._open_browser_when_ready("http://localhost:8000/", timeout=1)

    assert calls == [
        "http://localhost:8000/api/health",
        "http://localhost:8000/api/health",
    ]
    assert opened == ["http://localhost:8000/"]


def test_browser_opens_if_port_listening_when_health_blocked(monkeypatch):
    """健康检查被本机代理误判时，只要端口在监听就仍打开页面。"""
    calls: list[str] = []

    class Opener:
        def open(self, url, timeout):
            calls.append(url)
            raise OSError("blocked by proxy")

    monkeypatch.setattr(main.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(main.urllib.request, "build_opener", lambda _handler: Opener())
    monkeypatch.setattr(main, "_port_listening", lambda _port: True)
    opened: list[str] = []
    monkeypatch.setattr(main, "_open_browser", opened.append)

    main._open_browser_when_ready("http://localhost:8000/", timeout=0.01)

    assert calls and set(calls) == {"http://localhost:8000/api/health"}
    assert opened == ["http://localhost:8000/"]


def test_browser_not_opened_when_service_never_listens(monkeypatch, capsys):
    """服务彻底没起来时不要打开必然报错的页面，改为打印诊断信息。"""

    class Opener:
        def open(self, _url, _timeout):
            raise OSError("not listening")

    monkeypatch.setattr(main.time, "sleep", lambda _seconds: None)
    monkeypatch.setattr(main.urllib.request, "build_opener", lambda _handler: Opener())
    monkeypatch.setattr(main, "_port_listening", lambda _port: False)
    opened: list[str] = []
    monkeypatch.setattr(main, "_open_browser", opened.append)

    main._open_browser_when_ready("http://localhost:8000/", timeout=0.01)

    assert opened == []
    assert "服务未能监听端口" in capsys.readouterr().err


def test_port_listening_treats_firewall_timeout_as_listening(monkeypatch):
    """回环 SYN 被防火墙丢弃时连接超时，但端口其实在监听。"""

    def timeout(*_args, **_kwargs):
        raise TimeoutError("timed out")

    monkeypatch.setattr(main.socket, "create_connection", timeout)
    assert main._port_listening(8000) is True


def test_port_listening_rejects_connection_refused(monkeypatch):
    def refused(*_args, **_kwargs):
        raise ConnectionRefusedError("refused")

    monkeypatch.setattr(main.socket, "create_connection", refused)
    assert main._port_listening(8000) is False


def test_port_listening_accepts_live_socket(monkeypatch):
    class FakeSocket:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    monkeypatch.setattr(main.socket, "create_connection", lambda *_args, **_kwargs: FakeSocket())
    assert main._port_listening(8000) is True


def test_firewall_rule_is_ensured_for_frozen_build(monkeypatch, tmp_path):
    """冻结版启动必须申请防火墙入站放行，否则浏览器连不上本机服务。"""
    calls: list[Path] = []
    monkeypatch.setattr(main.sys, "frozen", True, raising=False)
    monkeypatch.setattr(main.os, "name", "nt")
    monkeypatch.setattr(main, "sys", main.sys)

    from convert_tool.infrastructure import firewall

    monkeypatch.setattr(
        firewall,
        "ensure_firewall_rule",
        lambda path, **_kwargs: calls.append(path) or True,
    )

    main._ensure_firewall_rule()

    assert calls == [Path(main.sys.executable).resolve()]


def test_firewall_rule_not_required_for_source_run(monkeypatch):
    """源码运行（python.exe）不需要防火墙放行，不应弹 UAC。"""
    called: list[bool] = []
    monkeypatch.setattr(main.sys, "frozen", False, raising=False)

    from convert_tool.infrastructure import firewall

    monkeypatch.setattr(
        firewall,
        "ensure_firewall_rule",
        lambda path, **_kwargs: called.append(True) or True,
    )

    main._ensure_firewall_rule()

    assert called == []


def test_log_dir_follows_frozen_storage(monkeypatch, tmp_path):
    """日志要跟着 exe 同级的 storage 走，不能写进每次打包都会清空的 _internal。"""
    monkeypatch.delenv("CONVERT_LOG_DIR", raising=False)
    monkeypatch.delenv("CONVERT_STORAGE_DIR", raising=False)
    monkeypatch.setattr(main.sys, "frozen", True, raising=False)
    monkeypatch.setattr(main.sys, "executable", str(tmp_path / "bundle" / "server.exe"))

    settings = main._settings()

    assert main._log_dir_for(settings) == (tmp_path / "bundle" / "storage" / "logs").resolve()


def test_log_dir_respects_explicit_override(monkeypatch, tmp_path):
    monkeypatch.setenv("CONVERT_LOG_DIR", str(tmp_path / "custom"))
    settings = Settings(storage_dir=tmp_path / "storage", web_dir=tmp_path / "web")
    assert main._log_dir_for(settings) is None


def test_browser_uses_system_default_first(monkeypatch):
    """默认浏览器优先：别人电脑上不一定装了 Chrome，不能写死浏览器。"""
    opened: list[str] = []
    monkeypatch.setattr(main.webbrowser, "open", lambda url: opened.append(url) or True)
    monkeypatch.setattr(main, "_open_browser_direct", lambda url: opened.append("direct"))

    main._open_browser("http://localhost:8000/")

    assert opened == ["http://localhost:8000/"]


def test_browser_falls_back_to_direct_launch(monkeypatch):
    opened: list[str] = []
    monkeypatch.setattr(main.webbrowser, "open", lambda _url: False)
    monkeypatch.setattr(main, "_open_browser_direct", opened.append)

    main._open_browser("http://localhost:8000/")

    assert opened == ["http://localhost:8000/"]


def test_browser_falls_back_when_default_handler_raises(monkeypatch):
    opened: list[str] = []

    def boom(_url):
        raise OSError("no default browser")

    monkeypatch.setattr(main.webbrowser, "open", boom)
    monkeypatch.setattr(main, "_open_browser_direct", opened.append)

    main._open_browser("http://localhost:8000/")

    assert opened == ["http://localhost:8000/"]


def test_port_available_reports_listening_port_as_busy():
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen(1)
        port = occupied.getsockname()[1]
        assert main._port_available("127.0.0.1", port) is False
