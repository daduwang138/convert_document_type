"""Windows 防火墙放行规则：检测在 PowerShell 内完成，提权不能阻塞启动。"""

from __future__ import annotations

import subprocess

import pytest

from convert_tool.infrastructure import firewall


class _Result:
    def __init__(self, stdout: str) -> None:
        self.stdout = stdout


def test_rule_detected_by_ascii_marker(monkeypatch):
    """规则判定只认 yes 标记：中文路径回显经过代码页转码后不可用于比对。"""
    monkeypatch.setattr(firewall.subprocess, "run", lambda *a, **k: _Result("yes\n"))
    assert firewall._rule_exists(firewall.Path(r"E:\某目录\文档转换服务.exe")) is True


def test_single_quote_in_exe_path_is_escaped_for_powershell(monkeypatch):
    captured: list[str] = []

    def capture(command, **_kwargs):
        captured.append(command[-1])
        return _Result("no\n")

    monkeypatch.setattr(firewall.subprocess, "run", capture)

    assert firewall._rule_exists(firewall.Path(r"E:\Bob's apps\convert.exe")) is False

    script = captured[0]
    assert "'E:\\Bob''s apps\\convert.exe'" in script


def test_rule_missing_when_only_path_echoed(monkeypatch):
    monkeypatch.setattr(firewall.subprocess, "run", lambda *a, **k: _Result("E:\\x\\app.exe\n"))
    assert firewall._rule_exists(firewall.Path(r"E:\x\app.exe")) is False


def test_rule_check_survives_powershell_failure(monkeypatch):
    def boom(*_args, **_kwargs):
        raise subprocess.TimeoutExpired(cmd="powershell", timeout=20)

    monkeypatch.setattr(firewall.subprocess, "run", boom)
    assert firewall._rule_exists(firewall.Path(r"E:\x\app.exe")) is False


def test_elevation_runs_in_background_and_polls(monkeypatch):
    """UAC 弹窗可能一直没人点，确保流程不挂在提权调用上。"""
    answers = iter([False, False, True])
    monkeypatch.setattr(firewall, "_is_windows", lambda: True)
    monkeypatch.setattr(firewall, "_rule_exists", lambda _path: next(answers))
    started: list[object] = []
    monkeypatch.setattr(firewall, "_add_rule", lambda path: started.append(path) or True)
    monkeypatch.setattr(firewall.time, "sleep", lambda _seconds: None)

    allowed = firewall.ensure_firewall_rule(firewall.sys.executable, wait_seconds=5)

    assert allowed is True
    assert started == [firewall.Path(firewall.sys.executable).resolve()]


def test_elevation_gives_up_after_deadline(monkeypatch):
    monkeypatch.setattr(firewall, "_is_windows", lambda: True)
    monkeypatch.setattr(firewall, "_rule_exists", lambda _path: False)
    monkeypatch.setattr(firewall, "_add_rule", lambda _path: True)
    monkeypatch.setattr(firewall.time, "sleep", lambda _seconds: None)
    ticks = iter([0.0, 0.0, 99.0])
    monkeypatch.setattr(firewall.time, "monotonic", lambda: next(ticks))

    assert firewall.ensure_firewall_rule(firewall.sys.executable, wait_seconds=1) is False


def test_non_windows_needs_no_rule(monkeypatch):
    monkeypatch.setattr(firewall, "_is_windows", lambda: False)
    assert firewall.ensure_firewall_rule(firewall.sys.executable) is True


@pytest.mark.parametrize("wait", [0.0, 3.0])
def test_missing_exe_is_not_allowed(tmp_path, wait):
    assert firewall.ensure_firewall_rule(tmp_path / "nope.exe", wait_seconds=wait) is False
