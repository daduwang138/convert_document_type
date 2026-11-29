"""桌面入口的纯函数守卫：端口归属探测与失败留痕。

GUI/线程主流程不做端到端测试（依赖 webview 与真实端口），
这里只锁住可单测的判定与诊断逻辑。
"""

from __future__ import annotations

import importlib.util

from tests.conftest import ROOT

_spec = importlib.util.spec_from_file_location("desktop_entry", ROOT / "desktop.py")
assert _spec is not None and _spec.loader is not None
desktop = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(desktop)


class _FakeResponse:
    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    def read(self) -> bytes:
        return self._payload

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


def test_our_service_ready_accepts_health_shape(monkeypatch):
    body = b'{"tasks": 0, "pending": 0, "running": 0}'
    monkeypatch.setattr(desktop, "urlopen", lambda url, timeout: _FakeResponse(body))
    assert desktop._our_service_ready("127.0.0.1", 8000) is True


def test_our_service_ready_rejects_foreign_payload(monkeypatch):
    monkeypatch.setattr(
        desktop, "urlopen", lambda url, timeout: _FakeResponse(b"<html>other</html>")
    )
    assert desktop._our_service_ready("127.0.0.1", 8000) is False


def test_our_service_ready_rejects_missing_tasks_key(monkeypatch):
    monkeypatch.setattr(desktop, "urlopen", lambda url, timeout: _FakeResponse(b'{"ok": true}'))
    assert desktop._our_service_ready("127.0.0.1", 8000) is False


def test_our_service_ready_rejects_unreachable(monkeypatch):
    def _raise(url, timeout):
        raise OSError("connection refused")

    monkeypatch.setattr(desktop, "urlopen", _raise)
    assert desktop._our_service_ready("127.0.0.1", 8000) is False


def test_wait_our_service_times_out_fast(monkeypatch):
    monkeypatch.setattr(desktop, "_our_service_ready", lambda host, port: False)
    assert desktop._wait_our_service("127.0.0.1", 8000, timeout=0.1) is False


def test_write_error_log_persists_message_and_traceback(tmp_path, monkeypatch):
    monkeypatch.setenv("CONVERT_STORAGE_DIR", str(tmp_path))
    desktop._write_error_log("窗口启动失败", RuntimeError("WebView2 missing"))
    content = (tmp_path / "startup-error.log").read_text(encoding="utf-8")
    assert "窗口启动失败" in content
    assert "RuntimeError" in content
    assert "WebView2 missing" in content


def test_write_error_log_survives_unwritable_dir(tmp_path, monkeypatch):
    blocker = tmp_path / "file-not-dir"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setenv("CONVERT_STORAGE_DIR", str(blocker))
    desktop._write_error_log("msg")  # 不应抛异常
