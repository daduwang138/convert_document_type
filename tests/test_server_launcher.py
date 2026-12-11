"""浏览器模式启动器：打包路径、端口顺延与 PID 文件的契约。"""

from __future__ import annotations

import os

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
