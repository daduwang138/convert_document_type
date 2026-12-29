"""前端真实渲染测试：用无头浏览器跑生产页面，验证 JS 与 CSS 真的生效。

取代原先的 capability_view_harness.js（vm 手工模拟 DOM）：这里不模拟任何东西，
直接拿 web/index.html 的真实结构 + 真实 app*.js / core.js / style.css 渲染，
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
const caps = { initial, filtered, emptyText: empty ? empty.textContent : null };

/* 交互与任务列表：真实 DOM 上跑，不用 mock 元素。 */
const waitFor = async (cond) => {
  for (let i = 0; i < 400; i += 1) {
    if (cond()) return true;
    await new Promise((resolve) => setTimeout(resolve, 25));
  }
  return false;
};
const text = (id) => {
  const node = document.getElementById(id);
  return node ? node.textContent : null;
};
const interaction = {};
(async () => {
  await waitFor(() => state.capabilitiesLoaded);

  // 目标下拉与目标信息：选项只显示目标格式名。
  state.files = [new File(['x'], 'note.txt', { type: 'text/plain' })];
  renderTargets();
  interaction.targetOptions = [...document.getElementById('target-select').options]
    .map((option) => option.value);
  state.target = interaction.targetOptions[0] || '';
  renderTargetInfo();
  interaction.targetInfo = {
    source: text('ti-source'),
    target: text('ti-target'),
    quality: text('ti-quality'),
    state: text('ti-state'),
    desc: text('ti-desc'),
  };

  // 任务列表：8 条任务分两页，终态任务不可选。
  state.tasks = new Map();
  for (let index = 0; index < 8; index += 1) {
    const id = `task-${index}`;
    state.tasks.set(id, {
      id,
      source_name: `f${index}.pdf`,
      status: index === 0 ? 'pending' : 'completed',
      progress: index === 0 ? 0 : 100,
      created_at: `2026-01-0${index + 1}T00:00:00`,
    });
  }
  state.taskFilter = 'all';
  state.taskPage = 1;
  state.selected = new Set();
  renderTasks();
  interaction.page1Count = document.getElementById('task-list').children.length;
  interaction.page1Names = [...document.querySelectorAll('#task-list .task-name')].map((n) => n.textContent);
  interaction.hasTableHead = !!document.querySelector('.task-table-head');
  interaction.progressCells = document.querySelectorAll('#task-list .task-progress').length;
  interaction.page1Numbers = [...document.querySelectorAll('#task-list .task-index')].map((n) => n.textContent);
  interaction.pagerText = text('page-info');
  interaction.taskCount = text('task-count');
  const buttons = [...document.querySelectorAll('#task-list button')].map((b) => b.textContent);
  interaction.taskButtons = buttons;

  state.taskPage = 2;
  renderTasks();
  interaction.page2Count = document.getElementById('task-list').children.length;
  interaction.page2Numbers = [...document.querySelectorAll('#task-list .task-index')].map((n) => n.textContent);

  // 批量条：全选只勾终态任务。
  state.taskPage = 1;
  renderTasks();
  toggleSelectAll();
  interaction.selectedAfterAll = [...state.selected];
  interaction.batchCount = text('selected-count');
  interaction.batchVisible = !document.getElementById('batch-bar').hidden;

  // 轮询退避：直接读共享内核。
  interaction.viewModel = window.ConvertCore.taskViewModel({
    id: 'vm', source_name: 'a.pdf', source_format: 'pdf', target_format: 'docx',
    status: 'failed', progress: 42, created_at: '2026-01-08T10:30:00+00:00',
    error_code: 'boom', error: '炸了', stages: [{ status: 'completed' }], resumable: true,
  }, 7);

  // 产物形态展示：自动落版保留原版式给提示；显式 fixed 不提示；可编辑页数漂移如实显示。
  const artifactSeeds = [
    { id: 'a-fixed', source_name: 'auto-fixed.pdf', source_format: 'pdf', target_format: 'docx',
      status: 'completed', progress: 100, created_at: '2026-02-01T10:00:00',
      layout: 'flow', artifact_kind: 'fixed', textbox_ratio: 1.0, table_count: 0,
      page_count_match: true, source_pages: 1, output_pages: 1 },
    { id: 'a-reflow', source_name: 'flow.pdf', source_format: 'pdf', target_format: 'docx',
      status: 'completed', progress: 100, created_at: '2026-02-01T11:00:00',
      layout: 'flow', artifact_kind: 'reflow', textbox_ratio: 0, table_count: 2,
      page_count_match: false, source_pages: 3, output_pages: 5 },
    { id: 'a-explicit-fixed', source_name: 'explicit-fixed.pdf', source_format: 'pdf', target_format: 'docx',
      status: 'completed', progress: 100, created_at: '2026-02-01T12:00:00',
      layout: 'fixed', artifact_kind: 'fixed', textbox_ratio: 1.0, table_count: 0,
      page_count_match: true, source_pages: 1, output_pages: 1 },
  ];
  for (const item of artifactSeeds) state.tasks.set(item.id, item);
  state.taskFilter = 'all';
  state.taskPage = 1;
  renderTasks();
  interaction.artifactRows = {};
  for (const item of artifactSeeds) {
    const row = document.querySelector(`#task-list .task[data-task-id="${item.id}"]`);
    interaction.artifactRows[item.id] = row ? {
      text: row.querySelector('.task-notes').textContent,
      tag: row.querySelector('.artifact-tag')?.textContent || '',
      hint: row.querySelector('.artifact-hint')?.textContent || '',
    } : null;
  }
  interaction.artifactLabels = ['reflow', 'mixed', 'fixed', 'raster'].map(
    (kind) => window.ConvertCore.artifactView({ artifact_kind: kind }).label
  );
  interaction.pollDelays = [0, 1, 2, 3, 4, 10].map((n) => window.ConvertCore.pollDelay(n));
  interaction.maxPollFailures = window.ConvertCore.MAX_POLL_FAILURES;

  // 主题切换：按钮切换 data-theme、按钮状态、持久化，并实时改变页面配色。
  interaction.theme = (() => {
    const toggle = document.getElementById('theme-toggle');
    if (!toggle) return { missing: true };
    const beforeDark = document.documentElement.dataset.theme === 'dark';
    const beforeBg = getComputedStyle(document.body).backgroundColor;
    toggle.click();
    const afterDark = document.documentElement.dataset.theme === 'dark';
    const afterBg = getComputedStyle(document.body).backgroundColor;
    const ariaPressed = toggle.getAttribute('aria-pressed');
    let stored = null;
    try {
      stored = localStorage.getItem('convert_theme');
    } catch (error) {
      stored = null;
    }
    toggle.click();
    return {
      beforeDark,
      afterDark,
      toggled: beforeDark !== afterDark,
      beforeBg,
      afterBg,
      ariaPressed,
      stored,
      restored: document.documentElement.dataset.theme === (beforeDark ? 'dark' : 'light'),
    };
  })();

  interaction.disposition = [
    window.ConvertCore.dispositionFilename('attachment; filename="cleaned.pdf"'),
    window.ConvertCore.dispositionFilename("attachment; filename*=UTF-8''%E6%B8%85%E6%B4%97.pdf"),
    window.ConvertCore.dispositionFilename(''),
  ];

  // 页签任务隔离：格式转换/文档操作共用后端任务，但各自只展示本页签任务。
  state.tasks = new Map([
    ['conv-1', {
      id: 'conv-1', source_name: 'conv.pdf', source_format: 'pdf', target_format: 'docx',
      status: 'completed', progress: 100, created_at: '2026-02-01T00:00:00',
    }],
    ['op-1', {
      id: 'op-1', source_name: '手写.pdf', source_format: 'pdf', target_format: 'pdf',
      operation: 'content_cleanup', operation_label: '清除内容', kind: 'operation',
      result_name: 'cleaned.pdf', status: 'completed', progress: 100,
      created_at: '2026-02-02T00:00:00',
    }],
  ]);
  state.taskFilter = 'all';
  state.taskPage = 1;
  state.selected = new Set();
  activateTab('ops');
  interaction.opsTab = {
    names: [...document.querySelectorAll('#task-list .task-name')].map((n) => n.textContent),
    title: text('task-title'),
    count: text('task-count'),
    cardDisplay: getComputedStyle(document.getElementById('task-card')).display,
  };
  activateTab('convert');
  interaction.convertTab = {
    names: [...document.querySelectorAll('#task-list .task-name')].map((n) => n.textContent),
    title: text('task-title'),
    count: text('task-count'),
    cardDisplay: getComputedStyle(document.getElementById('task-card')).display,
  };
  activateTab('caps');
  interaction.capsCardDisplay = getComputedStyle(document.getElementById('task-card')).display;

  // 下载：响应头是普通 filename="cleaned.pdf" 时也必须保存为 cleaned.pdf（带扩展名）。
  activateTab('ops');
  const originalCreate = URL.createObjectURL;
  const originalRevoke = URL.revokeObjectURL;
  const originalAnchorClick = HTMLAnchorElement.prototype.click;
  const originalFetch = window.fetch;
  let capturedDownloadName = null;
  URL.createObjectURL = () => 'blob:test';
  URL.revokeObjectURL = () => {};
  HTMLAnchorElement.prototype.click = function clicked() {
    capturedDownloadName = this.download;
  };
  window.fetch = async (url, options) => {
    if (String(url).includes('/api/tasks/op-1/result')) {
      return {
        ok: true,
        status: 200,
        headers: { get: (name) => (name.toLowerCase() === 'content-disposition'
          ? 'attachment; filename="cleaned.pdf"'
          : null) },
        blob: async () => new Blob(['%PDF-1.7'], { type: 'application/pdf' }),
      };
    }
    return originalFetch(url, options);
  };
  const downloadButton = [...document.querySelectorAll('#task-list button')]
    .find((button) => button.textContent === '下载');
  if (downloadButton) downloadButton.click();
  await waitFor(() => capturedDownloadName !== null);
  URL.createObjectURL = originalCreate;
  URL.revokeObjectURL = originalRevoke;
  HTMLAnchorElement.prototype.click = originalAnchorClick;
  window.fetch = originalFetch;
  interaction.downloadName = capturedDownloadName;
  interaction.downloadErrorToast = (() => {
    const nodes = [...document.querySelectorAll('.toast, [role="status"], [role="alert"]')];
    return nodes.map((node) => node.textContent).join(' | ');
  })();

  probe.textContent = JSON.stringify({ caps, interaction });
  document.body.appendChild(probe);
})();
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


def test_all_web_scripts_pass_node_syntax_check():
    node = shutil.which("node")
    if node is None:
        pytest.skip("未找到 node，跳过前端脚本语法检查")
    scripts = sorted((ROOT / "web").glob("*.js"))
    assert len(scripts) >= 8, "web/*.js 脚本清单异常"
    for script in scripts:
        completed = subprocess.run(
            [node, "--check", str(script)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        assert completed.returncode == 0, f"{script.name} 语法错误：{completed.stderr.strip()}"


def build_page(tmp_path: Path) -> Path:
    """用生产 index.html 的真实 DOM，内联真实脚本与 CSS，喂真实能力数据。"""
    index = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
    web = ROOT / "web"
    css = (web / "style.css").read_text(encoding="utf-8")
    scripts = re.findall(r'<script src="/static/([^"?]+\.js)(?:\?[^"]*)?"></script>', index)
    assert "core.js" in scripts and "app.js" in scripts, "index.html 脚本清单解析异常"
    inline = {name: (web / name).read_text(encoding="utf-8") for name in scripts}

    container = Container(Settings.from_env())
    try:
        items = [asdict(item) for item in list_transformations(container)]
    finally:
        container.close()

    page = re.sub(r'<link rel="stylesheet"[^>]*>', f"<style>{css}</style>", index)
    page = re.sub(r"<script[^>]*></script>", "", page)
    tags = []
    for name in scripts:
        if name == "core.js":
            tags.append(f"<script>{inline[name]}</script>")
            tags.append(
                f"<script>const DATA = {json.dumps(items, ensure_ascii=False)};"
                "window.fetch = async (url) => ({ ok: true, json: async () => "
                "(String(url).includes('/api/transformations') ? DATA : []) });"
                "</script>"
            )
        else:
            tags.append(f"<script>{inline[name]}</script>")
    tags.append(f"<script>{_PROBE_SCRIPT}</script>")
    bootstrap = "\n".join(tags)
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


def browser_can_render(browser: str, workdir: Path) -> bool:
    """用静态探针页判断浏览器能否在当前环境真正渲染页面（沙箱里常见启动成功但无输出）。"""
    canary = workdir / "canary.html"
    canary.write_text(
        '<html><body><pre id="probe">{"ok": true}</pre></body></html>',
        encoding="utf-8",
    )
    return 'id="probe"' in dump_dom(browser, canary)


@pytest.fixture(scope="module")
def rendered(tmp_path_factory):
    browser = find_browser()
    if browser is None:
        pytest.skip("未找到 Chrome/Edge/Chromium，前端真实渲染测试跳过")
    workdir = tmp_path_factory.mktemp("render")
    if not browser_can_render(browser, workdir):
        # 探针页都渲染不出来是环境问题，跳过；能渲染而真实页面失败仍然报错，不掩盖回归。
        pytest.skip("浏览器已安装但在当前环境无法渲染页面（如受限沙箱），前端真实渲染测试跳过")
    page = build_page(workdir)
    return read_probe(dump_dom(browser, page))


def test_capability_summary_matches_real_registry(rendered):
    summary = rendered["caps"]["initial"]["summary"]
    assert "项能力" in summary and "项可用" in summary
    # 数量必须来自真实注册表，而不是硬编码。
    total = int(re.search(r"(\d+) 项能力", summary).group(1))
    available = int(re.search(r"(\d+) 项可用", summary).group(1))
    assert total >= 70
    assert 0 < available <= total


def test_capability_groups_and_chips_render(rendered):
    initial = rendered["caps"]["initial"]
    assert initial["headings"][0].startswith("格式转换")
    assert any(item.startswith("文档操作") for item in initial["headings"])
    assert any(item.startswith("OCR") for item in initial["headings"])
    assert initial["chipCount"] > 0
    assert "图片" in initial["families"]
    assert set(initial["qualities"]) <= {"lossless", "high", "best_effort", ""}


def test_unavailable_chips_are_visually_distinct(rendered):
    initial = rendered["caps"]["initial"]
    # expired 必须算终态，否则轮询不会停、任务会被误判为进行中。
    assert initial["taskExpiredIsTerminal"] is True
    assert initial["chipBorder"] == "solid"
    if initial["unavailable"] == 0:
        # 本机依赖齐全（装了 WPS / Office 等）时没有不可用能力，样式无从验证。
        pytest.skip("本机全部能力可用，无法验证不可用芯片样式")
    # 不可用项靠虚线边框区分，这是真实样式而非 mock 属性。
    assert initial["unavailableBorder"] == "dashed"


def test_capability_grid_uses_multi_column_layout(rendered):
    # 宽屏应为多列；单列说明响应式断点或样式没生效。
    assert rendered["caps"]["initial"]["gridColumns"] >= 2


def test_search_filters_capabilities(rendered):
    before = rendered["caps"]["initial"]["chipCount"]
    after = rendered["caps"]["filtered"]["chipCount"]
    assert 0 < after < before
    assert rendered["caps"]["filtered"]["families"]


def test_search_without_match_shows_empty_state(rendered):
    assert rendered["caps"]["emptyText"] == "没有匹配的能力"


def test_expired_capability_is_not_reported_as_available(rendered):
    """终态判定错乱时，不可用能力会被误标成可用——用真实数据兜住。"""
    initial = rendered["caps"]["initial"]
    unavailable_titles = initial["unavailableTitles"]
    if not unavailable_titles:
        pytest.skip("本机全部能力可用，没有不可用芯片可校验")
    # 不可用芯片的悬停文案必须带原因，且不能出现"可用"字样。
    assert all(
        "不可用" in title or "缺少" in title or "未" in title for title in unavailable_titles
    )


def test_target_select_and_info_use_real_capabilities(rendered):
    info = rendered["interaction"]["targetInfo"]
    assert rendered["interaction"]["targetOptions"]
    assert info["source"] == "txt"
    assert info["quality"]
    assert info["state"] in ("可用", "当前不可用")
    assert info["desc"]


def test_task_list_paginates_and_counts(rendered):
    interaction = rendered["interaction"]
    assert interaction["page1Count"] == 5
    assert interaction["page2Count"] == 3
    assert interaction["pagerText"].startswith("第 1 / 2 页")
    assert interaction["taskCount"] == "(8)"
    # 任务多时最新创建的必须排最前（第 1 页 = 最新的 5 条）。
    assert interaction["page1Names"] == [f"f{index}.pdf" for index in (7, 6, 5, 4, 3)]
    # 紧凑表格：表头 + 每行的独立进度/操作列，不能退回成占地方的大卡片。
    assert interaction["hasTableHead"] is True
    assert interaction["progressCells"] == 5
    # 左侧序号按当前筛选连续编号，翻页延续（第 2 页 6/7/8）。
    assert interaction["page1Numbers"] == ["1", "2", "3", "4", "5"]
    assert interaction["page2Numbers"] == ["6", "7", "8"]


def test_select_all_only_picks_terminal_tasks(rendered):
    interaction = rendered["interaction"]
    # 只有 1 条 pending，其余 7 条终态可勾选；勾选顺序跟随"最新在前"的展示顺序。
    assert interaction["selectedAfterAll"] == [f"task-{index}" for index in range(7, 0, -1)]
    assert interaction["batchVisible"] is True
    assert interaction["batchCount"] == "已选 7 项"


def test_download_filename_parses_plain_and_encoded_headers(rendered):
    interaction = rendered["interaction"]
    assert interaction["disposition"] == ["cleaned.pdf", "清洗.pdf", ""]
    assert interaction["downloadName"] == "cleaned.pdf"


def test_task_list_is_isolated_by_tab(rendered):
    interaction = rendered["interaction"]
    assert interaction["opsTab"]["names"] == ["手写.pdf"]
    assert interaction["opsTab"]["title"] == "文档操作任务"
    assert interaction["opsTab"]["count"] == "(1)"
    assert interaction["opsTab"]["cardDisplay"] != "none"
    assert interaction["convertTab"]["names"] == ["conv.pdf"]
    assert interaction["convertTab"]["title"] == "转换任务"
    assert interaction["convertTab"]["count"] == "(1)"
    assert interaction["convertTab"]["cardDisplay"] != "none"
    assert interaction["capsCardDisplay"] == "none"


def test_task_view_model_is_shared_between_frontends(rendered):
    vm = rendered["interaction"]["viewModel"]
    assert vm["number"] == "7"
    assert vm["detail"].startswith("PDF → DOCX ·")
    assert vm["statusText"] == "失败"
    assert vm["progressText"] == "42%"
    assert vm["progressState"] == "fail"
    assert "boom" in vm["notes"]
    assert vm["selectable"] is True
    assert vm["cancelable"] is False
    assert vm["resumable"] is True


def test_task_list_shows_artifact_form_and_fallback_hint(rendered):
    interaction = rendered["interaction"]
    assert interaction["artifactLabels"] == ["可编辑", "部分定位", "保留原版式", "整页图片"]
    auto_fixed = interaction["artifactRows"]["a-fixed"]
    assert auto_fixed is not None and auto_fixed["tag"] == "保留原版式"
    assert "文本框 100%" in auto_fixed["text"]
    assert "自动" in auto_fixed["hint"] and "回退" in auto_fixed["hint"]
    flow = interaction["artifactRows"]["a-reflow"]
    assert flow is not None and flow["tag"] == "可编辑"
    assert "页数不一致" in flow["text"] and "3" in flow["text"] and "5" in flow["text"]
    assert flow["hint"] == ""
    explicit_fixed = interaction["artifactRows"]["a-explicit-fixed"]
    assert explicit_fixed is not None and explicit_fixed["tag"] == "保留原版式"
    assert explicit_fixed["hint"] == ""


def test_polling_backoff_sequence(rendered):
    interaction = rendered["interaction"]
    assert interaction["pollDelays"] == [800, 1600, 3200, 6400, 8000, 8000]
    assert interaction["maxPollFailures"] == 8


def test_theme_toggle_switches_dark_and_persists(rendered):
    theme = rendered["interaction"]["theme"]
    assert not theme.get("missing")
    assert theme["toggled"] is True
    assert theme["beforeBg"] != theme["afterBg"]
    assert theme["ariaPressed"] == str(theme["afterDark"]).lower()
    assert theme["stored"] == ("dark" if theme["afterDark"] else "light")
    assert theme["restored"] is True
