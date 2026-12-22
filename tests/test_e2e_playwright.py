"""Playwright 真实服务端到端冒烟：浏览器按钮 → 真实 HTTP 后端 → 下载落盘。

与 test_frontend_render.py 的离线探针页不同，这里不替换 fetch、不内联脚本：
起一个临时存储的 uvicorn 服务，用真实 Chromium/Edge 操作生产页面，覆盖两条用户主链路：

1. 格式转换：上传 → 选目标 → 提交 → 任务只在「格式转换」出现 → 下载文件名与文件头正确；
2. 文档操作：上传 → 提交 → 任务只在「文档操作」出现 → 刷新后仍在原页签 → 下载正确。

浏览器不可用时按项目约定 skip；页面能打开后的任何失败都必须暴露，不静默跳过。
"""

from __future__ import annotations

import os
import shutil
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import uvicorn

from convert_tool.config.settings import Settings
from convert_tool.interfaces.http.app import create_app
from tests.conftest import ROOT

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import Browser, Page, sync_playwright  # noqa: E402

_BROWSER_CANDIDATES = (
    "chrome",
    "msedge",
    "chromium",
    "google-chrome",
    "chromium-browser",
)
_BROWSER_PATHS = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
)
_FORMAT_WAIT_MS = 60_000
_DOWNLOAD_WAIT_MS = 30_000


def _find_browser() -> str | None:
    override = os.getenv("CONVERT_TEST_BROWSER")
    if override and Path(override).is_file():
        return override
    for name in _BROWSER_CANDIDATES:
        found = shutil.which(name)
        if found:
            return found
    for path in _BROWSER_PATHS:
        if Path(path).is_file():
            return path
    return None


@pytest.fixture(scope="module")
def browser() -> Iterator[Browser]:
    playwright = sync_playwright().start()
    executable = _find_browser()
    try:
        if executable:
            instance = playwright.chromium.launch(executable_path=executable, headless=True)
        else:
            instance = playwright.chromium.launch(headless=True)
    except Exception as error:  # 浏览器缺失/无法启动属于环境问题，明确跳过
        playwright.stop()
        pytest.skip(f"Playwright 无法启动浏览器，端到端测试跳过：{error}")
    try:
        yield instance
    finally:
        instance.close()
        playwright.stop()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture
def live_server(tmp_path: Path) -> Iterator[str]:
    """独立临时存储的真实 uvicorn 服务，避免污染本机 storage。"""
    settings = Settings(
        storage_dir=tmp_path / "storage",
        web_dir=ROOT / "web",
        open_browser=False,
        max_concurrent_batches=1,
        batch_task_workers=1,
    )
    app = create_app(settings)
    port = _free_port()
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        access_log=False,
        lifespan="on",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="playwright-e2e-server", daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 30
    ready = False
    while time.monotonic() < deadline:
        if server.started:
            try:
                if httpx.get(f"{base_url}/api/health", timeout=1).status_code == 200:
                    ready = True
                    break
            except httpx.HTTPError:
                pass
        if not thread.is_alive():
            break
        time.sleep(0.05)
    if not ready:
        server.should_exit = True
        thread.join(timeout=10)
        pytest.fail("临时 uvicorn 服务未在 30 秒内就绪")

    try:
        yield base_url
    finally:
        server.should_exit = True
        thread.join(timeout=30)
        if thread.is_alive():
            server.force_exit = True
            thread.join(timeout=10)


@pytest.fixture
def page(browser: Browser, live_server: str) -> Iterator[Page]:
    context = browser.new_context(accept_downloads=True, locale="zh-CN")
    page = context.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    try:
        yield page
        assert not errors, f"页面出现未捕获脚本错误：{errors}"
    finally:
        context.close()


def _open_app(page: Page, base_url: str) -> None:
    page.goto(f"{base_url}/?tab=convert", wait_until="domcontentloaded")
    page.wait_for_function(
        "() => typeof state !== 'undefined' && state.capabilitiesLoaded === true",
        timeout=_FORMAT_WAIT_MS,
    )
    assert not page.locator("#toast").inner_text().strip()


def _write_pdf(path: Path) -> None:
    pymupdf = pytest.importorskip("pymupdf")
    document = pymupdf.open()
    try:
        page = document.new_page()
        page.insert_text((72, 72), "playwright e2e sample")
        document.save(path)
    finally:
        document.close()


def _assert_task_isolated(page: Page, visible_name: str, hidden_name: str | None = None) -> None:
    names = page.locator("#task-list .task-name").all_text_contents()
    assert visible_name in names
    if hidden_name is not None:
        assert hidden_name not in names


def _download_row(page: Page, base_url: str, name: str, tmp_path: Path) -> tuple[str, bytes, str]:
    row = page.locator("#task-list .task").filter(has_text=name).first
    task_id = row.get_attribute("data-task-id") or ""
    assert task_id
    header_response = page.request.get(f"{base_url}/api/tasks/{task_id}/result")
    assert header_response.ok
    disposition = header_response.headers.get("content-disposition", "")
    assert "filename*=UTF-8''" in disposition
    with page.expect_download(timeout=_DOWNLOAD_WAIT_MS) as download_info:
        row.get_by_role("button", name="下载").click()
    download = download_info.value
    target = tmp_path / download.suggested_filename
    download.save_as(target)
    return download.suggested_filename, target.read_bytes(), disposition


def test_conversion_journey_tab_isolation_and_download(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    _open_app(page, live_server)
    source = tmp_path / "测试笔记.txt"
    source.write_text("playwright conversion journey", encoding="utf-8")

    page.set_input_files("#file-input", str(source))
    page.locator('#target-gallery .target-card[data-target="docx"]').click()
    page.locator("#convert-btn:not([disabled])").click()

    row = page.locator("#task-list .task").filter(has_text="测试笔记.txt").first
    row.wait_for(timeout=_DOWNLOAD_WAIT_MS)
    row.locator(".badge.completed").wait_for(timeout=_FORMAT_WAIT_MS)
    assert page.locator("#task-title").inner_text() == "转换任务"

    # 切到文档操作页签后不能看到转换任务；能力中心不显示任务卡片。
    page.locator('.tab-btn[data-tab="ops"]').click()
    page.wait_for_function(
        "() => document.getElementById('task-title').textContent === '文档操作任务'"
    )
    assert page.locator("#task-list .task").count() == 0
    assert page.locator("#task-card").is_visible()
    page.locator('.tab-btn[data-tab="caps"]').click()
    assert page.locator("#task-card").is_hidden()
    page.locator('.tab-btn[data-tab="convert"]').click()
    _assert_task_isolated(page, "测试笔记.txt")

    # 真实点击下载：中文文件名、扩展名和 OOXML 文件头必须同时正确。
    filename, payload, disposition = _download_row(page, live_server, "测试笔记.txt", tmp_path)
    assert filename == "测试笔记.docx"
    assert payload[:2] == b"PK", "下载内容不是 docx（ZIP）文件"
    assert "filename*=UTF-8''" in disposition
    assert (tmp_path / "测试笔记.docx").stat().st_size == len(payload)

    # 刷新后从后端恢复的任务仍然只属于「格式转换」页签。
    page.reload(wait_until="domcontentloaded")
    page.locator("#task-list .task").filter(has_text="测试笔记.txt").wait_for(timeout=30_000)
    page.locator('.tab-btn[data-tab="ops"]').click()
    page.wait_for_function(
        "() => document.getElementById('task-title').textContent === '文档操作任务'"
    )
    assert page.locator("#task-list .task").count() == 0


def test_operation_journey_tab_isolation_and_download(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    _open_app(page, live_server)
    pdf = tmp_path / "sample.pdf"
    _write_pdf(pdf)

    page.locator('.tab-btn[data-tab="ops"]').click()
    operation = page.locator('.op-card[data-operation="add_page_numbers"]')
    operation.wait_for(timeout=30_000)
    operation.click()
    assert page.locator("#operation-select").input_value() == "add_page_numbers"
    page.set_input_files("#operation-files", str(pdf))
    page.locator("#operation-run:not([disabled])").click()

    row = page.locator("#task-list .task").filter(has_text="sample.pdf").first
    row.wait_for(timeout=_DOWNLOAD_WAIT_MS)
    row.locator(".badge.completed").wait_for(timeout=_FORMAT_WAIT_MS)
    assert page.locator("#task-title").inner_text() == "文档操作任务"
    _assert_task_isolated(page, "sample.pdf")

    # 任务提交在文档操作，切到格式转换不能串台。
    page.locator('.tab-btn[data-tab="convert"]').click()
    page.wait_for_function("() => document.getElementById('task-title').textContent === '转换任务'")
    assert page.locator("#task-list .task").count() == 0

    # 刷新后任务仍然只在文档操作页签出现。
    page.reload(wait_until="domcontentloaded")
    page.wait_for_function(
        "() => typeof state !== 'undefined' && state.capabilitiesLoaded === true",
        timeout=_FORMAT_WAIT_MS,
    )
    page.locator('.tab-btn[data-tab="ops"]').click()
    page.locator("#task-list .task").filter(has_text="sample.pdf").wait_for(timeout=30_000)
    page.locator('.tab-btn[data-tab="convert"]').click()
    page.wait_for_function("() => document.getElementById('task-title').textContent === '转换任务'")
    assert page.locator("#task-list .task").count() == 0
    page.locator('.tab-btn[data-tab="ops"]').click()
    page.locator("#task-list .task").filter(has_text="sample.pdf").wait_for(timeout=30_000)

    filename, payload, disposition = _download_row(page, live_server, "sample.pdf", tmp_path)
    assert filename == "numbered.pdf"
    assert payload.startswith(b"%PDF"), "下载内容不是 PDF 文件"
    assert "numbered.pdf" in disposition
    assert (tmp_path / "numbered.pdf").stat().st_size == len(payload)
