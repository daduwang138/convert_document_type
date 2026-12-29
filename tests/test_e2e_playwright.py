"""Playwright 真实服务端到端冒烟：浏览器按钮 → 真实 HTTP 后端 → 下载落盘。

与 test_frontend_render.py 的离线探针页不同，这里不替换 fetch、不内联脚本：
起一个临时存储的 uvicorn 服务，用真实 Chromium/Edge 操作生产页面，覆盖两条用户主链路：

1. 格式转换：上传 → 选目标 → 提交 → 任务只在「格式转换」出现 → 下载文件名与文件头正确；
2. 文档操作：上传 → 提交 → 任务只在「文档操作」出现 → 刷新后仍在原页签 → 下载正确。

浏览器不可用时按项目约定 skip；页面能打开后的任何失败都必须暴露，不静默跳过。
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import threading
import time
import zipfile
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


def test_pdf_artifact_form_visible_and_restored_after_reload(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    """P1-01：真实上传 PDF 转 Word，任务列表显示产物形态并在刷新后保留。"""
    pymupdf = pytest.importorskip("pymupdf")
    two_col = tmp_path / "single_multicolumn.pdf"
    plain = tmp_path / "plain_flow.pdf"
    for target, dense in ((two_col, True), (plain, False)):
        document = pymupdf.open()
        try:
            p = document.new_page(width=595, height=842)
            if dense:
                for index in range(60):
                    y = 30 + index * 12
                    p.insert_text((30, y), f"Left line {index}")
                    p.insert_text((340, y), f"Right line {index}")
            else:
                p.insert_text((72, 100), "Plain editable body text for reflow check", fontsize=12)
            document.save(str(target))
        finally:
            document.close()

    _open_app(page, live_server)
    page.set_input_files("#file-input", [str(two_col), str(plain)])
    page.locator('#target-gallery .target-card[data-target="docx"]').click()
    page.locator('input[name="layout-mode"][value="flow"]').check()
    page.locator("#convert-btn:not([disabled])").click()

    for name in ("single_multicolumn.pdf", "plain_flow.pdf"):
        row = page.locator("#task-list .task").filter(has_text=name).first
        row.wait_for(timeout=_FORMAT_WAIT_MS)
        row.locator(".badge.completed").wait_for(timeout=_FORMAT_WAIT_MS)

    fixed_row = page.locator("#task-list .task").filter(has_text="single_multicolumn.pdf").first
    fixed_tag = fixed_row.locator(".artifact-tag")
    assert fixed_tag.inner_text() == "保留原版式"
    hint = fixed_row.locator(".artifact-hint").inner_text()
    assert "保留原版式" in hint and "回退" in hint

    flow_row = page.locator("#task-list .task").filter(has_text="plain_flow.pdf").first
    assert flow_row.locator(".artifact-tag").inner_text() == "可编辑"

    # 接口契约：不新增端点，现有 /api/tasks 直接返回产物形态字段。
    fixed_id = fixed_row.get_attribute("data-task-id") or ""
    payload = page.request.get(f"{live_server}/api/tasks?ids={fixed_id}").json()
    assert len(payload) == 1
    item = payload[0]
    assert item["artifact_kind"] == "fixed"
    assert item["textbox_ratio"] == 1.0
    assert item["table_count"] == 0
    assert "page_count_match" in item

    page.reload(wait_until="domcontentloaded")
    restored = page.locator("#task-list .task").filter(has_text="single_multicolumn.pdf").first
    restored.locator(".badge.completed").wait_for(timeout=_FORMAT_WAIT_MS)
    assert restored.locator(".artifact-tag").inner_text() == "保留原版式"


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


# 全能力前端契约与 24 项文档操作全链路巡检：按真实按钮走一遍，输出用独立语义校验器检查。
def _write_pdf_lines(
    path: Path,
    pages: list[str],
    *,
    annotate: bool = False,
) -> Path:
    pymupdf = pytest.importorskip("pymupdf")
    document = pymupdf.open()
    try:
        for index, text in enumerate(pages):
            page = document.new_page(width=595, height=842)
            page.insert_text((60, 70), text, fontsize=11, fontname="china-s")
            if annotate and index == 0:
                annotation = page.add_freetext_annot(
                    pymupdf.Rect(72, 120, 260, 160), "已审阅", fontsize=11
                )
                annotation.update()
        document.save(path)
    finally:
        document.close()
    return path


def _build_operation_fixtures(tmp_path: Path) -> dict[str, list[Path]]:
    """为 24 项操作各自生成最小可验证输入，文件名带操作前缀便于定位任务行。"""
    base = tmp_path / "_base"
    base.mkdir(parents=True, exist_ok=True)
    pymupdf = pytest.importorskip("pymupdf")
    from docx import Document
    from PIL import Image
    from pptx import Presentation

    body_pdf = _write_pdf_lines(base / "body.pdf", ["alpha beta gamma", "alpha beta gamma"])
    invoice_pdf = _write_pdf_lines(
        base / "invoice.pdf",
        [
            "增值税电子普通发票",
            "发票代码: 031002100311",
            "发票号码: 12345678",
            "开票日期: 2026年11月20日",
            "购买方名称: 某某科技有限公司",
            "销售方名称: 另一家服务有限公司",
            "金额: 1000.00",
            "税额: 130.00",
            "价税合计: 1130.00",
        ],
    )
    cleanup_pdf = _write_pdf_lines(base / "cleanup.pdf", ["REMOVEME kept body"])
    outline_pdf = base / "outline.pdf"
    outline = pymupdf.open()
    try:
        first = outline.new_page(width=595, height=842)
        first.insert_text((72, 70), "Report 2026", fontsize=20)
        first.insert_text((72, 130), "1. Introduction", fontsize=14)
        for index in range(4):
            first.insert_text((72, 170 + index * 24), f"Intro body line {index}", fontsize=10)
        second = outline.new_page(width=595, height=842)
        second.insert_text((72, 70), "2. Results", fontsize=14)
        for index in range(4):
            second.insert_text((72, 130 + index * 24), f"Result body {index}", fontsize=10)
        outline.save(outline_pdf)
    finally:
        outline.close()
    annotated_pdf = _write_pdf_lines(
        base / "annotated.pdf", ["annotation page one", "annotation page two"], annotate=True
    )
    form_pdf = base / "form.pdf"
    document = pymupdf.open()
    try:
        page = document.new_page()
        widget = pymupdf.Widget()
        widget.field_type = pymupdf.PDF_WIDGET_TYPE_TEXT
        widget.field_name = "name"
        widget.rect = pymupdf.Rect(50, 50, 250, 80)
        page.add_widget(widget)
        document.save(form_pdf)
    finally:
        document.close()
    image_a = base / "red.png"
    image_b = base / "blue.png"
    Image.new("RGB", (60, 40), "red").save(image_a)
    Image.new("RGB", (60, 40), "blue").save(image_b)
    word = base / "sample.docx"
    docx = Document()
    docx.add_paragraph("hello docx")
    docx.save(word)
    ppt = base / "sample.pptx"
    presentation = Presentation()
    presentation.slides.add_slide(presentation.slide_layouts[6])
    presentation.save(ppt)

    sources: dict[str, list[Path]] = {
        "add_page_numbers": [body_pdf],
        "add_watermark": [body_pdf],
        "classify_archive": [invoice_pdf, body_pdf],
        "content_cleanup": [cleanup_pdf],
        "crop_pdf": [body_pdf],
        "extract_fields": [invoice_pdf],
        "fill_pdf_form": [form_pdf],
        "image_collage": [image_a, image_b],
        "images_to_pdf": [image_a, image_b],
        "invoice_ledger": [invoice_pdf],
        "manage_pages": [body_pdf],
        "merge_documents": [body_pdf],
        "merge_documents_images": [body_pdf],
        "merge_presentation": [ppt],
        "merge_word": [word],
        "pdf_annotations": [annotated_pdf],
        "pdf_compare": [body_pdf, invoice_pdf],
        "pdf_edit_content": [body_pdf],
        "pdf_edit_text": [body_pdf],
        "pdf_optimize": [body_pdf],
        "pdf_outline": [outline_pdf],
        "pdf_password": [body_pdf],
        "rotate_pdf": [body_pdf],
        "split_pdf": [body_pdf],
    }
    fixtures: dict[str, list[Path]] = {}
    for operation, files in sources.items():
        copied: list[Path] = []
        for source_file in files:
            target = tmp_path / f"{operation}__{source_file.name}"
            shutil.copyfile(source_file, target)
            copied.append(target)
        fixtures[operation] = copied
    return fixtures


_OPERATION_PARAMS: dict[str, dict[str, str]] = {
    "content_cleanup": {"mode": "text", "text": "REMOVEME"},
    "crop_pdf": {"left": "10", "right": "10", "top": "10", "bottom": "10"},
    "fill_pdf_form": {"fields": '{"name": "张三"}'},
    "pdf_edit_content": {"replacements": '[{"old":"alpha","new":"alphX"}]'},
    "pdf_edit_text": {"replacements": '[{"old":"alpha","new":"alphX"}]'},
    "pdf_password": {"user_pw": "secret"},
}

_OPERATION_RESULTS: dict[str, str] = {
    "add_page_numbers": "numbered.pdf",
    "add_watermark": "watermarked.pdf",
    "classify_archive": "classified.zip",
    "content_cleanup": "cleaned.pdf",
    "crop_pdf": "cropped.pdf",
    "extract_fields": "extracted.json",
    "fill_pdf_form": "filled.pdf",
    "image_collage": "collage.png",
    "images_to_pdf": "merged_images.pdf",
    "invoice_ledger": "invoice_ledger.xlsx",
    "manage_pages": "managed.pdf",
    "merge_documents": "merged.pdf",
    "merge_documents_images": "merged_images.zip",
    "merge_presentation": "merged.pptx",
    "merge_word": "merged.docx",
    "pdf_annotations": "annotations.json",
    "pdf_compare": "comparison.md",
    "pdf_edit_content": "edited.pdf",
    "pdf_edit_text": "edited.pdf",
    "pdf_optimize": "optimized.pdf",
    "pdf_outline": "outline.md",
    "pdf_password": "secured.pdf",
    "rotate_pdf": "rotated.pdf",
    "split_pdf": "pages.zip",
}


def _open_pdf(path: Path, password: str | None = None):
    pymupdf = pytest.importorskip("pymupdf")
    document = pymupdf.open(path)
    if password is not None:
        assert document.needs_pass, f"{path.name} 应保持加密状态"
        assert document.authenticate(password), "输出 PDF 密码不正确"
        return document
    assert not document.needs_pass, f"{path.name} 不期望加密"
    return document


def _pdf_text(path: Path) -> tuple[int, str]:
    document = _open_pdf(path)
    try:
        return document.page_count, "\n".join(page.get_text() for page in document)
    finally:
        document.close()


def _validate_operation(op: str, path: Path) -> None:
    """按操作语义断言输出，不拿后端实现自身生成的文件做字节对照。"""
    if op == "add_page_numbers":
        pages, text = _pdf_text(path)
        assert pages == 2 and "1" in text and "2" in text
    elif op == "add_watermark":
        _, text = _pdf_text(path)
        assert "内部资料" in text
    elif op == "classify_archive":
        from convert_tool.infrastructure.operations.classify import MANIFEST_NAME

        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            manifest = json.loads(archive.read(MANIFEST_NAME).decode("utf-8"))
        assert any(name.endswith(".pdf") for name in names)
        assert manifest["total"] == 2
    elif op == "content_cleanup":
        _, text = _pdf_text(path)
        assert "REMOVEME" not in text and "kept" in text
    elif op == "crop_pdf":
        document = _open_pdf(path)
        try:
            page = document[0]
            assert page.rect.width < 595 and page.rect.height < 842
        finally:
            document.close()
    elif op == "extract_fields":
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert payload["template"] == "invoice"
        assert payload["fields"]["invoice_number"] == "12345678"
    elif op == "fill_pdf_form":
        document = _open_pdf(path)
        try:
            values = [widget.field_value for page in document for widget in page.widgets()]
        finally:
            document.close()
        assert "张三" in values
    elif op == "image_collage":
        from PIL import Image

        with Image.open(path) as image:
            assert image.format == "PNG"
            assert image.width >= 60 and image.height >= 40
    elif op == "images_to_pdf":
        document = _open_pdf(path)
        try:
            assert document.page_count == 2
        finally:
            document.close()
    elif op == "invoice_ledger":
        from openpyxl import load_workbook

        workbook = load_workbook(path, read_only=True)
        try:
            sheet = workbook.active
            rows = list(sheet.iter_rows(values_only=True))
        finally:
            workbook.close()
        assert len(rows) >= 2
        assert any("12345678" in str(cell) for row in rows for cell in row if cell is not None)
    elif op == "manage_pages":
        pages, _ = _pdf_text(path)
        assert pages == 2
    elif op == "merge_documents":
        pages, _ = _pdf_text(path)
        assert pages == 2
    elif op == "merge_documents_images":
        with zipfile.ZipFile(path) as archive:
            names = [name for name in archive.namelist() if name.lower().endswith(".png")]
        assert len(names) == 2
    elif op == "merge_presentation":
        from pptx import Presentation

        presentation = Presentation(str(path))
        assert len(presentation.slides) == 1
    elif op == "merge_word":
        from docx import Document

        text = "\n".join(paragraph.text for paragraph in Document(str(path)).paragraphs)
        assert "hello docx" in text
    elif op == "pdf_annotations":
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert payload["total"] >= 1
        assert payload["annotations"][0]["content"] == "已审阅"
    elif op == "pdf_compare":
        text = path.read_text(encoding="utf-8")
        assert len(text.strip()) > 0
        assert "差异" in text or "评分" in text
    elif op in {"pdf_edit_content", "pdf_edit_text"}:
        _, text = _pdf_text(path)
        assert "alphX" in text
    elif op == "pdf_optimize":
        assert path.read_bytes().startswith(b"%PDF")
    elif op == "pdf_outline":
        text = path.read_text(encoding="utf-8")
        assert "Report 2026" in text and "Introduction" in text and "Results" in text
    elif op == "pdf_password":
        document = _open_pdf(path, password="secret")
        document.close()
    elif op == "rotate_pdf":
        document = _open_pdf(path)
        try:
            assert document[0].rotation == 90
        finally:
            document.close()
    elif op == "split_pdf":
        with zipfile.ZipFile(path) as archive:
            assert archive.namelist() == ["page_001.pdf", "page_002.pdf"]
    else:
        raise AssertionError(f"缺少操作的语义校验器：{op}")


def test_all_capabilities_and_operation_forms_exposed(page: Page, live_server: str) -> None:
    _open_app(page, live_server)
    items = page.request.get(f"{live_server}/api/transformations").json()
    counts = {
        kind: sum(1 for item in items if item["kind"] == kind)
        for kind in ("conversion", "operation", "ocr")
    }
    assert counts["operation"] == 24, "操作清单数量变化时需同步全量巡检用例"
    assert counts["conversion"] >= 177

    # 能力中心必须把接口返回的全部能力逐项渲染出来，不能静默漏项。
    page.locator('.tab-btn[data-tab="caps"]').click()
    conversion_items = [item for item in items if item["kind"] == "conversion"]
    expected_chips = page.evaluate(
        "(items) => ConvertCore.groupConversions(items)"
        ".reduce((total, group) => total + group.targets.length, 0)",
        conversion_items,
    )
    expected_chips += counts["operation"] + counts["ocr"]
    assert page.locator(".cap-chip").count() == expected_chips
    assert page.locator("#cap-result-count").inner_text() == f"显示 {len(items)} / {len(items)} 项"
    assert f"{len(items)} 项能力" in (page.locator("#cap-summary").text_content() or "")
    # 24 个操作芯片全部可点击跳转，转换/OCR 芯片不可点击。
    assert page.locator(".cap-chip.clickable").count() == counts["operation"]

    # 24 项操作都必须有卡片、可选择、参数渲染与默认值一致，并遵守文件数量门槛。
    page.locator('.tab-btn[data-tab="ops"]').click()
    cards = page.locator("#op-list .op-card")
    cards.first.wait_for(timeout=30_000)
    api_operations = {item["identifier"] for item in items if item["kind"] == "operation"}
    card_operations = {
        cards.nth(index).get_attribute("data-operation") for index in range(cards.count())
    }
    assert card_operations == api_operations

    for operation in sorted(api_operations):
        page.locator(f'.op-card[data-operation="{operation}"]').click()
        assert page.locator("#operation-select").input_value() == operation
        rendered = page.evaluate(
            """(op) => {
              const all = OPERATION_FIELDS[op] || [];
              const visible = all.filter((field) => !field.showWhen || field.showWhen.values.includes(
                (all.find((entry) => entry.key === field.showWhen.key) || {}).default
              ));
              return {
                expected: visible.map((field) => ({
                  key: field.key,
                  tag: field.type === 'select' ? 'SELECT' : 'INPUT',
                  type: field.type === 'select' ? 'select-one' : field.type,
                  value: String(field.default),
                  options: field.type === 'select' ? field.options.map((option) => option[0]) : [],
                })),
                actual: [...document.querySelectorAll('#operation-params [data-key]')].map((node) => ({
                  key: node.dataset.key,
                  tag: node.tagName,
                  type: node.type || 'select-one',
                  value: node.value,
                  options: node.tagName === 'SELECT' ? [...node.options].map((option) => option.value) : [],
                })),
              };
            }""",
            operation,
        )
        assert rendered["actual"] == rendered["expected"], f"{operation} 参数渲染与字段定义不一致"
        assert page.locator("#operation-run").is_disabled()
        assert "需要" in page.locator("#operation-hint").inner_text()

    # 分流字段切换后应按 showWhen 收缩/展开，而不是把所有参数堆在一起。
    page.locator('.op-card[data-operation="pdf_edit_content"]').click()
    page.locator('#operation-params [data-key="action"]').select_option("annotate")
    keys = {
        page.locator("#operation-params [data-key]").nth(index).get_attribute("data-key")
        for index in range(page.locator("#operation-params [data-key]").count())
    }
    assert {"action", "page", "rect", "style", "content", "text"} <= keys
    assert "replacements" not in keys


def test_all_24_operations_execute_through_ui_and_outputs_are_valid(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    _open_app(page, live_server)
    fixtures = _build_operation_fixtures(tmp_path)
    assert set(fixtures) == set(_OPERATION_RESULTS)
    assert set(_OPERATION_PARAMS) <= set(fixtures)

    page.locator('.tab-btn[data-tab="ops"]').click()
    page.locator("#op-list .op-card").first.wait_for(timeout=30_000)

    for operation in _OPERATION_RESULTS:
        files = fixtures[operation]
        params = _OPERATION_PARAMS.get(operation, {})
        card = page.locator(f'.op-card[data-operation="{operation}"]')
        card.click()
        assert page.locator("#operation-select").input_value() == operation
        for key, value in params.items():
            field = page.locator(f'#operation-params [data-key="{key}"]')
            if field.evaluate("(node) => node.tagName === 'SELECT'"):
                field.select_option(value)
            else:
                field.fill(value)
        page.set_input_files("#operation-files", [str(path) for path in files])
        page.locator("#operation-run:not([disabled])").click()

        source_name = files[0].name
        row = page.locator("#task-list .task").filter(has_text=source_name).first
        row.wait_for(timeout=_DOWNLOAD_WAIT_MS)
        try:
            row.locator(".badge.completed").wait_for(timeout=_FORMAT_WAIT_MS)
        except Exception as error:
            notes = row.locator(".task-notes").inner_text()
            raise AssertionError(f"{operation} 未完成，任务备注：{notes}") from error

        download_dir = tmp_path / "downloads" / operation
        download_dir.mkdir(parents=True, exist_ok=True)
        filename, payload, disposition = _download_row(page, live_server, source_name, download_dir)
        expected_name = _OPERATION_RESULTS[operation]
        assert filename == expected_name, f"{operation} 下载文件名错误：{filename}"
        assert "filename*=UTF-8''" in disposition
        saved = download_dir / filename
        assert saved.stat().st_size == len(payload)
        _validate_operation(operation, saved)


def _write_png(path: Path, size: tuple[int, int] = (300, 200)) -> Path:
    from PIL import Image

    Image.new("RGB", size, "orange").save(path)
    return path


def test_image_export_options_reach_backend_and_resize_output(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    _open_app(page, live_server)
    image = _write_png(tmp_path / "photo.png")
    page.set_input_files("#file-input", str(image))
    page.locator('#target-gallery .target-card[data-target="jpg"]').click()
    export_box = page.locator("#image-export-field details")
    export_box.locator("summary").click()
    page.locator("#img-width").fill("100")
    page.locator("#img-height").fill("60")
    page.locator('#target-gallery .target-card[data-target="jpg"]').click()
    page.locator("#convert-btn:not([disabled])").click()

    row = page.locator("#task-list .task").filter(has_text="photo.png").first
    row.locator(".badge.completed").wait_for(timeout=_FORMAT_WAIT_MS)
    filename, payload, _ = _download_row(page, live_server, "photo.png", tmp_path)
    assert filename == "photo.jpg"
    assert payload[:2] == b"\xff\xd8", "下载内容不是 JPEG 文件"
    from PIL import Image

    saved = tmp_path / filename
    with Image.open(saved) as output:
        assert output.format == "JPEG"
        assert output.width <= 100 and output.height <= 60


def test_batch_conversion_and_archive_download(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    _open_app(page, live_server)
    first = tmp_path / "batch_one.txt"
    second = tmp_path / "batch_two.txt"
    first.write_text("batch one", encoding="utf-8")
    second.write_text("batch two", encoding="utf-8")
    page.set_input_files("#file-input", [str(first), str(second)])
    page.locator('#target-gallery .target-card[data-target="docx"]').click()
    page.locator("#convert-btn:not([disabled])").click()
    page.locator("#task-list .task .badge.completed").nth(1).wait_for(timeout=_FORMAT_WAIT_MS)

    page.locator("#select-all").check()
    assert page.locator("#selected-count").inner_text() == "已选 2 项"
    with page.expect_download(timeout=_DOWNLOAD_WAIT_MS) as download_info:
        page.locator("#batch-download").click()
    download = download_info.value
    archive_path = tmp_path / download.suggested_filename
    download.save_as(archive_path)
    assert archive_path.suffix == ".zip"
    with zipfile.ZipFile(archive_path) as archive:
        names = sorted(archive.namelist())
        assert names == ["batch_one.docx", "batch_two.docx"]
        for name in names:
            assert archive.read(name)[:2] == b"PK"


def test_operation_validation_error_is_shown_without_creating_task(
    page: Page, live_server: str, tmp_path: Path
) -> None:
    _open_app(page, live_server)
    page.locator('.tab-btn[data-tab="ops"]').click()
    page.locator('.op-card[data-operation="add_watermark"]').click()
    pdf = tmp_path / "error_case.pdf"
    _write_pdf(pdf)
    page.set_input_files("#operation-files", str(pdf))
    page.locator('#operation-params [data-key="text"]').fill("")
    page.locator("#operation-run:not([disabled])").click()
    page.wait_for_function(
        "() => (document.getElementById('toast').textContent || '').includes('text')"
        " || (document.getElementById('operation-hint').textContent || '').includes('text')",
        timeout=10_000,
    )
    assert page.locator("#task-list .task").count() == 0
    assert "text" in page.locator("#operation-hint").inner_text()
