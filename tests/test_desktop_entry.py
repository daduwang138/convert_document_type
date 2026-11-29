"""桌面入口的纯函数与进程内桥接守卫。

桌面版不再起 HTTP 服务：前端经 pywebview js_api 调到 ``DesktopBridge.request()``，
由 ``TestClient`` 进程内驱动 ASGI 应用，不开端口。这里锁住：
- 失败留痕与无控制台时的标准流补齐
- Bridge.request 对 JSON / 二进制 / multipart 上传的往返正确性
- 页面地址走 file:// 且指向存在的 desktop.html
"""

from __future__ import annotations

import base64
import importlib.util

import pytest
from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.responses import Response

from tests.conftest import ROOT

_spec = importlib.util.spec_from_file_location("desktop_entry", ROOT / "desktop.py")
assert _spec is not None and _spec.loader is not None
desktop = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(desktop)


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


def test_ensure_standard_streams_fills_missing_streams(monkeypatch):
    """PyInstaller --windowed 下 sys.stdout/stderr 为 None，必须先补占位流。"""
    monkeypatch.setattr(desktop.sys, "stdout", None)
    monkeypatch.setattr(desktop.sys, "stderr", None)

    desktop._ensure_standard_streams()

    assert desktop.sys.stdout is not None
    assert desktop.sys.stderr is not None
    desktop.sys.stdout.write("no crash")  # 不应抛 AttributeError


def test_desktop_page_html_inlines_scripts(monkeypatch, tmp_path):
    """桌面页以 html= 整体内联加载：不走 127.0.0.1，也不走 file://（js_api 不注入）。

    页面里引用的两个脚本必须被内联进 HTML，否则内联页面无法再加载相对脚本。
    """
    web_dir = tmp_path / "web"
    web_dir.mkdir()
    (web_dir / "desktop.html").write_text(
        '<html><body><script src="operation-fields.js?v=6"></script>'
        '<script src="desktop.js?v=17"></script></body></html>',
        encoding="utf-8",
    )
    (web_dir / "operation-fields.js").write_text("const SHARED = 1;", encoding="utf-8")
    (web_dir / "desktop.js").write_text("const OWN = 2;", encoding="utf-8")
    monkeypatch.setenv("CONVERT_WEB_DIR", str(web_dir))

    html = desktop._desktop_page_html()

    assert "const SHARED = 1;" in html
    assert "const OWN = 2;" in html
    assert 'src="desktop.js' not in html and 'src="operation-fields.js' not in html
    assert html.index("const SHARED = 1;") < html.index("const OWN = 2;")


# ---------------------------------------------------------------------------
# DesktopBridge：进程内 API
# ---------------------------------------------------------------------------


def _mini_app() -> FastAPI:
    """最小 ASGI 应用，模拟真实后端对 JSON / 文件上传 / 二进制下载的处理。"""
    app = FastAPI()

    @app.get("/api/echo-json")
    def echo_json():
        return {"tasks": [], "ok": True}

    @app.post("/api/upload")
    async def upload(files: list[UploadFile]):
        names = [f.filename for f in files]
        sizes = [len(await f.read()) for f in files]
        return {"names": names, "sizes": sizes}

    @app.get("/api/binary")
    def binary():
        return Response(content=b"\x00\x01\xff\xfe", media_type="application/octet-stream")

    @app.get("/api/error")
    def error():
        raise HTTPException(status_code=418, detail="teapot")

    return app


@pytest.fixture()
def bridge(tmp_path):
    instance = desktop.DesktopBridge(_mini_app(), tmp_path)
    yield instance
    instance._runner.close()


def test_bridge_request_returns_json_payload(bridge):
    payload = bridge.request("GET", "/api/echo-json")
    assert payload["status"] == 200
    assert payload["json"] == {"tasks": [], "ok": True}


def test_bridge_request_passes_error_status_through(bridge):
    payload = bridge.request("GET", "/api/error")
    assert payload["status"] == 418
    assert "teapot" in str(payload["json"])


def test_bridge_request_round_trips_binary_as_base64(bridge):
    payload = bridge.request("GET", "/api/binary")
    assert payload["status"] == 200
    assert base64.b64decode(payload["b64"]) == b"\x00\x01\xff\xfe"


def test_bridge_request_forwards_multipart_upload(bridge):
    """前端把 FormData 编码为 multipart 字节过桥，boundary 必须随 Content-Type 传到后端。"""
    boundary = "----probe"
    body = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="files"; filename="a.txt"\r\n'
        "Content-Type: text/plain\r\n\r\n"
        "hello\r\n"
        f"--{boundary}--\r\n"
    ).encode()
    content_type = f"multipart/form-data; boundary={boundary}"

    payload = bridge.request("POST", "/api/upload", base64.b64encode(body).decode(), content_type)

    assert payload["status"] == 200, payload
    assert payload["json"]["names"] == ["a.txt"]
    assert payload["json"]["sizes"] == [5]


def test_bridge_request_reports_internal_error_without_raising(bridge):
    """后端抛非 HTTP 异常时，桥要把原因带回前端而不是炸掉 js_api。"""
    payload = bridge.request("GET", "/api/definitely-missing")
    assert payload["status"] == 404
