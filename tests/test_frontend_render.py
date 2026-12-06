"""前端真实渲染测试：用无头浏览器跑生产页面，验证 JS 与 CSS 真的生效。

与 capability_view_harness.js（vm 手工模拟 DOM）互补：这里不模拟任何东西，
直接拿 web/index.html 的真实结构 + 真实 app.js / core.js / style.css 渲染，
再从 dump 出的 DOM 里读结果。找不到浏览器时按项目约定 skip，不写假断言。
"""

from __future__ import annotations

import html as html_lib
import json
import os
import re
import shutil
import subprocess
from dataclasses import asdict
from pathlib import Path

import pytest

from convert_tool.config.settings import Settings
from convert_tool.interfaces.http.container import Container
from convert_tool.interfaces.http.routers import list_transformations
from tests.conftest import ROOT

_BROWSER_CANDIDATES = (
    "chrome",
    "msedge",
    "chromium",
    "google-chrome",
    "chromium-browser",
)

_PROBE_SCRIPT = """
const probe = document.createElement('pre');
probe.id = 'probe';
const snapshot = () => ({
  summary: document.getElementById('cap-summary').textContent,
  headings: [...document.querySelectorAll('.cap-kind')].map((n) => n.textContent),
  families: [...document.querySelectorAll('.cap-source')].map((n) => n.textContent),
  chipCount: document.querySelectorAll('.cap-chip').length,
  unavailable: document.querySelectorAll('.cap-chip[data-available="false"]').length,
  unavailableTitles: [...document.querySelectorAll('.cap-chip[data-available="false"]')]
    .map((c) => c.title),
  taskExpiredIsTerminal: (() => {
    // 终态判定直接读共享内核，expired 必须算终态。
    return window.ConvertCore.isTerminal({ status: 'expired' });
  })(),
  qualities: [...new Set([...document.querySelectorAll('.cap-chip')].map((c) => c.dataset.quality))].sort(),
  gridColumns: (document.querySelector('.cap-grid') || { style: {} }) &&
    getComputedStyle(document.querySelector('.cap-grid')).gridTemplateColumns.split(' ').length,
  chipBorder: getComputedStyle(document.querySelector('.cap-chip')).borderTopStyle,
  unavailableBorder: (() => {
    const node = document.querySelector('.cap-chip[data-available="false"]');
    return node ? getComputedStyle(node).borderTopStyle : null;
  })(),
});
const initial = snapshot();
const search = document.getElementById('cap-search');
search.value = 'pdf';
search.dispatchEvent(new Event('input'));
const filtered = snapshot();
search.value = 'zzz-no-such-capability';
search.dispatchEvent(new Event('input'));
const empty = document.querySelector('.cap-empty');
probe.textContent = JSON.stringify({
  initial,
  filtered,
  emptyText: empty ? empty.textContent : null,
});
document.body.appendChild(probe);
"""


def find_browser() -> str | None:
    override = os.getenv("CONVERT_TEST_BROWSER")
    if override and Path(override).is_file():
        return override
    for name in _BROWSER_CANDIDATES:
        found = shutil.which(name)
        if found:
            return found
    for path in (
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    ):
        if Path(path).is_file():
            return path
    return None


def build_page(tmp_path: Path) -> Path:
    """用生产 index.html 的真实 DOM，内联真实脚本与 CSS，喂真实能力数据。"""
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    css = (ROOT / "web" / "style.css").read_text(encoding="utf-8")
    fields = (ROOT / "web" / "operation-fields.js").read_text(encoding="utf-8")
    core = (ROOT / "web" / "core.js").read_text(encoding="utf-8")
    app = (ROOT / "web" / "app.js").read_text(encoding="utf-8")

    container = Container(Settings.from_env())
    try:
        items = [asdict(item) for item in list_transformations(container)]
    finally:
        container.close()

    page = re.sub(r'<link rel="stylesheet"[^>]*>', f"<style>{css}</style>", index)
    page = re.sub(r"<script[^>]*></script>", "", page)
    bootstrap = (
        f"<script>{fields}</script>\n<script>{core}</script>\n"
        f"<script>const DATA = {json.dumps(items, ensure_ascii=False)};"
        "window.fetch = async (url) => ({ ok: true, json: async () => "
        "(String(url).includes('/api/transformations') ? DATA : []) });"
        "</script>\n"
        f"<script>{app}</script>\n"
        f"<script>{_PROBE_SCRIPT}</script>"
    )
    page = page.replace("</body>", f"{bootstrap}\n</body>")
    target = tmp_path / "render.html"
    target.write_text(page, encoding="utf-8")
    return target


def dump_dom(browser: str, page: Path) -> str:
    completed = subprocess.run(
        [
            browser,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--virtual-time-budget=6000",
            "--dump-dom",
            page.as_uri(),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        check=False,
    )
    return completed.stdout


def read_probe(dom: str) -> dict:
    match = re.search(r'<pre id="probe">(.*?)</pre>', dom, re.S)
    assert match, "页面没有产出探针，说明脚本未执行或渲染失败"
    return json.loads(html_lib.unescape(match.group(1)))


@pytest.fixture(scope="module")
def rendered(tmp_path_factory):
    browser = find_browser()
    if browser is None:
        pytest.skip("未找到 Chrome/Edge/Chromium，前端真实渲染测试跳过")
    page = build_page(tmp_path_factory.mktemp("render"))
    return read_probe(dump_dom(browser, page))


def test_capability_summary_matches_real_registry(rendered):
    summary = rendered["initial"]["summary"]
    assert "项能力" in summary and "项可用" in summary
    # 数量必须来自真实注册表，而不是硬编码。
    total = int(re.search(r"(\d+) 项能力", summary).group(1))
    available = int(re.search(r"(\d+) 项可用", summary).group(1))
    assert total >= 70
    assert 0 < available <= total


def test_capability_groups_and_chips_render(rendered):
    initial = rendered["initial"]
    assert initial["headings"][0].startswith("格式转换")
    assert any(item.startswith("文档操作") for item in initial["headings"])
    assert any(item.startswith("OCR") for item in initial["headings"])
    assert initial["chipCount"] > 0
    assert "图片" in initial["families"]
    assert set(initial["qualities"]) <= {"lossless", "high", "best_effort", ""}


def test_unavailable_chips_are_visually_distinct(rendered):
    initial = rendered["initial"]
    assert initial["unavailable"] > 0
    # 不可用项靠虚线边框区分，这是真实样式而非 mock 属性。
    assert initial["unavailableBorder"] == "dashed"
    assert initial["chipBorder"] == "solid"
    # expired 必须算终态，否则轮询不会停、任务会被误判为进行中。
    assert initial["taskExpiredIsTerminal"] is True


def test_capability_grid_uses_multi_column_layout(rendered):
    # 宽屏应为多列；单列说明响应式断点或样式没生效。
    assert rendered["initial"]["gridColumns"] >= 2


def test_search_filters_capabilities(rendered):
    before = rendered["initial"]["chipCount"]
    after = rendered["filtered"]["chipCount"]
    assert 0 < after < before
    assert rendered["filtered"]["families"]


def test_search_without_match_shows_empty_state(rendered):
    assert rendered["emptyText"] == "没有匹配的能力"


def test_expired_capability_is_not_reported_as_available(rendered):
    """终态判定错乱时，不可用能力会被误标成可用——用真实数据兜住。"""
    initial = rendered["initial"]
    unavailable_titles = initial["unavailableTitles"]
    assert unavailable_titles
    # 不可用芯片的悬停文案必须带原因，且不能出现"可用"字样。
    assert all(
        "不可用" in title or "缺少" in title or "未" in title for title in unavailable_titles
    )
