const {
  QUALITY_TEXT: QUALITY,
  KIND_LABEL,
  TASK_PAGE_SIZE,
  POLL_INTERVAL,
  MAX_POLL_FAILURES,
  MAX_POLL_DELAY,
  formatOf,
  isTerminal,
  pollDelay,
  formatSize: humanSize,
  errorMessage,
  apiErrorMessage,
  nowIso: coreNowIso,
  filteredTasks: coreFilteredTasks,
  taskViewModel: coreTaskViewModel,
  paginate,
  groupConversions,
} = window.ConvertCore;

// 首次用 ?token=xxx 打开后保存到 sessionStorage，后续请求自动携带。
const urlToken = new URLSearchParams(location.search).get('token');
if (urlToken) {
  sessionStorage.setItem('convert_token', urlToken);
  // token 已存入 sessionStorage，从地址栏移除，避免分享链接或截屏时泄露。
  const clean = new URL(location.href);
  clean.searchParams.delete('token');
  history.replaceState(null, '', clean);
}
function apiFetch(url, options = {}) {
  const token = sessionStorage.getItem('convert_token');
  const headers = new Headers(options.headers || {});
  if (token) headers.set('Authorization', `Bearer ${token}`);
  return fetch(url, { ...options, headers });
}

// 服务冷启动可能耗时数秒（加载依赖、迁移数据库）。页面先到、服务后 listening
// 是正常时序，启动阶段对网络错误做有限重试，避免把竞态误报成「服务连不上」。
const STARTUP_RETRIES = 20;
const STARTUP_RETRY_DELAY = 500;

function isNetworkError(error) {
  return error instanceof TypeError || error?.name === 'TypeError';
}

async function waitForService() {
  for (let attempt = 0; attempt < STARTUP_RETRIES; attempt += 1) {
    try {
      const response = await apiFetch('/api/health');
      if (response.ok) return true;
    } catch (error) {
      if (!isNetworkError(error)) throw error;
    }
    setHint(`正在等待本地服务启动…（${attempt + 1}/${STARTUP_RETRIES}）`);
    await new Promise((resolve) => setTimeout(resolve, STARTUP_RETRY_DELAY));
  }
  return false;
}

async function bootstrap() {
  if (location.protocol === 'file:') {
    // 双击 HTML 时 /api 会被解析成 file:// 路径。用一次真实请求确认，
    // 而不是只凭协议判断，避免误伤可注入 API 的离线测试页。
    try {
      const response = await apiFetch('/api/health');
      if (!response.ok) throw new Error('service unreachable');
    } catch (error) {
      const message = '请通过服务启动后给出的 http://localhost:端口/ 地址访问，不要直接双击页面文件';
      setHint(message, true);
      toast(message, true);
      return;
    }
  }
  const ready = await waitForService();
  if (!ready) {
    const message = '本地服务启动超时，请确认控制台仍在运行；若端口被占用可刷新页面重试';
    setHint(message, true);
    toast(message, true);
    return;
  }
  await Promise.all([restoreTasks(), loadCapabilities()]);
}

const state = {
  transformations: [],
  capabilities: [],
  capabilitiesLoaded: false,
  capabilitiesError: null,
  ocrCapability: null,
  operations: [],
  operationFiles: [],
  files: [],
  target: '',
  layout: 'flow',
  tasks: new Map(),
  taskTotal: 0,
  selected: new Set(),
  taskFilter: 'all',
  taskPage: 1,
  timer: null,
  pollFailures: 0,
  pollController: null,
  pollGeneration: 0,
  understanding: null,
  parseFile: null,
};

const $ = (id) => document.getElementById(id);
const dropzone = $('dropzone');
const fileInput = $('file-input');
const fileList = $('file-list');
const targetSelect = $('target-select');
const pdfPassword = $('pdf-password');
const targetInfo = $('target-info');
const layoutField = $('layout-field');
const layoutRadios = layoutField ? [...layoutField.querySelectorAll('input[name="layout-mode"]')] : [];
const convertBtn = $('convert-btn');
const taskList = $('task-list');
const taskCount = $('task-count');
const taskFilter = $('task-filter');
const batchBar = $('batch-bar');
const selectedCount = $('selected-count');
const batchDownload = $('batch-download');
const batchDelete = $('batch-delete');
const batchClear = $('batch-clear');
const selectAll = $('select-all');
const clearCompleted = $('clear-completed');
const taskPager = $('task-pager');
const pageInfo = $('page-info');
const pagePrev = $('page-prev');
const pageNext = $('page-next');
const tabTaskCount = $('tab-task-count');
const downloadAll = $('download-all');
const hint = $('hint');
const operationSelect = $('operation-select');
const operationInput = $('operation-files');
const operationPick = $('operation-pick');
const operationRun = $('operation-run');
const operationFilesLabel = $('operation-files-label');
const operationHint = $('operation-hint');
const operationParams = $('operation-params');

const ocrStatusNode = $('ocr-status');
const understandBtn = $('understand-btn');
const understandResult = $('understand-result');
const understandNotes = $('understand-notes');
const understandExport = $('understand-export');
const understandExportMd = $('understand-export-md');
const understandExportDocx = $('understand-export-docx');
const understandPick = $('understand-pick');
const understandFile = $('understand-file');
const understandTarget = $('understand-target');


function downloadBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

function toast(message, isError = false) {
  const node = $('toast');
  node.textContent = message;
  node.className = `toast show${isError ? ' error' : ''}`;
  clearTimeout(node._timer);
  node._timer = setTimeout(() => { node.className = 'toast'; }, 3500);
}

/* 自绘确认条：统一交互样式，避免浏览器原生 confirm 打断页面。 */
function confirmToast(message) {
  return new Promise((resolve) => {
    const node = $('toast');
    node.textContent = '';
    node.className = 'toast show confirm';
    const text = document.createElement('span');
    text.textContent = message;
    const ok = document.createElement('button');
    ok.className = 'btn small primary'; ok.textContent = '确认';
    ok.onclick = () => { finish(true); };
    const cancel = document.createElement('button');
    cancel.className = 'btn small ghost'; cancel.textContent = '取消';
    cancel.onclick = () => { finish(false); };
    node.append(text, ok, cancel);
    clearTimeout(node._timer);
    function finish(result) {
      node.className = 'toast';
      node.textContent = '';
      clearTimeout(node._timer);
      resolve(result);
    }
  });
}

function setHint(message, isError = false) {
  hint.textContent = message;
  hint.className = isError ? 'hint error' : 'hint';
}

function fileKey(file) {
  return `${file.name}:${file.size}:${file.lastModified}:${file.type}`;
}

function addFiles(incoming) {
  const known = new Set(state.files.map(fileKey));
  for (const file of incoming) {
    const key = fileKey(file);
    if (!known.has(key)) {
      state.files.push(file);
      known.add(key);
    }
  }
  renderFiles();
  renderTargets();
}

function renderFiles() {
  fileList.innerHTML = '';
  state.files.forEach((file, index) => {
    const item = document.createElement('li');
    item.className = 'file-item';

    const ext = document.createElement('span');
    ext.className = 'file-ext';
    ext.textContent = formatOf(file.name);

    const name = document.createElement('span');
    name.className = 'file-name';
    name.textContent = file.name;

    const size = document.createElement('span');
    size.className = 'file-size';
    size.textContent = humanSize(file.size);

    const remove = document.createElement('button');
    remove.className = 'remove-btn';
    remove.type = 'button';
    remove.textContent = '×';
    remove.title = '移除';
    remove.onclick = () => {
      state.files.splice(index, 1);
      renderFiles();
      renderTargets();
    };

    item.append(ext, name, size, remove);
    fileList.appendChild(item);
  });
}

function targetsFor(files) {
  const byTarget = new Map();
  for (const capability of state.capabilities) {
    if (!byTarget.has(capability.target)) byTarget.set(capability.target, new Set());
    byTarget.get(capability.target).add(capability.source);
  }
  return [...byTarget.entries()]
    .filter(([, sources]) => files.every((file) => sources.has(formatOf(file.name))))
    .map(([target]) => target)
    .sort();
}

function renderTargets() {
  targetSelect.innerHTML = '';

  const showPlaceholder = (message) => {
    targetSelect.appendChild(new Option(message, ''));
    targetSelect.disabled = true;
    state.target = '';
    convertBtn.disabled = true;
    targetInfo.hidden = true;
    if (layoutField) layoutField.hidden = true;
  };

  if (!state.capabilitiesLoaded) {
    showPlaceholder(state.capabilitiesError || '正在加载转换能力…');
    setHint(state.capabilitiesError || '正在加载转换能力…', Boolean(state.capabilitiesError));
    return;
  }
  if (!state.files.length) {
    showPlaceholder('请先添加文件');
    setHint('尚未添加文件');
    return;
  }

  const sources = [...new Set(state.files.map((file) => formatOf(file.name)))];
  const unsupported = state.files
    .map((file) => file.name)
    .filter((name) => !state.capabilities.some((item) => item.source === formatOf(name)));
  const targets = targetsFor(state.files);

  if (!targets.length) {
    showPlaceholder('所选文件暂无共同的目标格式');
    setHint(unsupported.length ? `暂不支持这些文件：${unsupported.join('、')}` : '所选文件组合暂无共同目标格式', true);
    return;
  }

  const previous = state.target;
  let firstEnabled = null;
  for (const target of targets) {
    const rows = state.capabilities.filter(
      (item) => item.target === target && sources.includes(item.source)
    );
    const enabled = sources.every((source) =>
      rows.some((item) => item.source === source && item.available)
    );
    const primary = rows.find((item) => item.source === sources[0] && item.available)
      || rows.find((item) => item.source === sources[0])
      || rows.find((item) => item.available)
      || rows[0];
    if (enabled && !firstEnabled) firstEnabled = target;

    const option = new Option(enabled ? target.toUpperCase() : `${target.toUpperCase()}（不可用）`, target);
    option.disabled = !enabled;
    targetSelect.appendChild(option);
  }

  const availableTargets = new Set(targets.filter((t) =>
    sources.every((src) => state.capabilities.some((c) =>
      c.target === t && c.source === src && c.available))
  ));
  state.target = availableTargets.has(previous) ? previous : (firstEnabled || '');
  targetSelect.value = state.target;
  targetSelect.disabled = !firstEnabled;
  convertBtn.disabled = !state.target || unsupported.length > 0;
  setHint(unsupported.length ? `请先移除暂不支持的文件：${unsupported.join('、')}` : '',
    Boolean(unsupported.length) || !firstEnabled);
  renderTargetInfo();
}

function renderLayoutField() {
  if (!layoutField) return;
  const sources = [...new Set(state.files.map((file) => formatOf(file.name)))];
  const visible = state.target === 'docx' && sources.includes('pdf');
  layoutField.hidden = !visible;
  if (!visible) return;
  layoutRadios.forEach((radio) => {
    radio.checked = radio.value === state.layout;
  });
}

function renderTargetInfo() {
  const target = state.target;
  renderLayoutField();
  const sources = [...new Set(state.files.map((file) => formatOf(file.name)))];
  const item = state.capabilities.find(
    (cap) => cap.target === target && sources.includes(cap.source)
  );
  if (!target || !item) {
    targetInfo.hidden = true;
    return;
  }
  targetInfo.hidden = false;
  $('ti-source').textContent = sources.join(', ');
  $('ti-target').textContent = target;
  $('ti-quality').textContent = QUALITY[item.quality] || item.quality || '';
  const available = sources.every((source) =>
    state.capabilities.some((cap) =>
      cap.target === target && cap.source === source && cap.available)
  );
  const stateNode = $('ti-state');
  stateNode.textContent = available ? '可用' : (item.reason || '当前不可用');
  stateNode.className = available ? 'state-ok' : 'state-off';
  $('ti-desc').textContent = item.label;
  const hintNode = $('ti-hint');
  if (item.hint) {
    hintNode.textContent = item.hint;
    hintNode.hidden = false;
  } else {
    hintNode.textContent = '';
    hintNode.hidden = true;
  }
}

targetSelect.addEventListener('change', () => {
  state.target = targetSelect.value;
  renderLayoutField();
  renderTargetInfo();
  setHint('');
});

layoutRadios.forEach((radio) => {
  radio.addEventListener('change', () => {
    if (radio.checked) state.layout = radio.value;
  });
});

function capChip(item, text) {
  const chip = document.createElement('span');
  chip.className = 'cap-chip';
  chip.dataset.quality = item.quality || '';
  chip.dataset.available = String(item.available);
  chip.title = item.available
    ? `${item.label} · ${QUALITY[item.quality] || item.quality || ''}`
    : `${item.label} · ${item.reason || '不可用'}`;
  chip.textContent = text;
  return chip;
}

function renderSummary() {
  const all = state.transformations;
  const available = all.filter((item) => item.available).length;
  const missing = all.length - available;
  const summary = $('cap-summary');
  summary.innerHTML = `<span class="cap-stat"><b>${all.length}</b> 项能力</span>`
    + `<span class="cap-stat ok"><b>${available}</b> 项可用</span>`
    + (missing ? `<span class="cap-stat warn"><b>${missing}</b> 项需额外依赖</span>` : '');
}

function renderMatrix() {
  const body = $('matrix-body');
  const query = ($('cap-search').value || '').trim().toLowerCase();
  const onlyAvailable = $('cap-only-available').checked;
  body.innerHTML = '';
  let shown = 0;
  for (const kind of ['conversion', 'operation', 'ocr', 'understanding']) {
    const items = state.transformations.filter((item) => item.kind === kind);
    const matched = items.filter((item) =>
      (!onlyAvailable || item.available)
      && (!query
        || `${item.label} ${item.source || ''} ${item.target || ''} ${item.identifier || ''}`
          .toLowerCase().includes(query))
    );
    if (!matched.length) continue;
    shown += matched.length;
    const heading = document.createElement('div');
    heading.className = 'cap-kind';
    heading.textContent = `${KIND_LABEL[kind] || kind}（${matched.length}）`;
    body.appendChild(heading);

    if (kind === 'conversion') {
      const grid = document.createElement('div');
      grid.className = 'cap-grid';
      for (const { family, targets: entries } of groupConversions(matched)) {
        const row = document.createElement('div');
        row.className = 'cap-group';
        const sourceNode = document.createElement('div');
        sourceNode.className = 'cap-source';
        sourceNode.textContent = family;
        const targets = document.createElement('div');
        targets.className = 'cap-targets';
        for (const { target, item } of entries) {
          targets.appendChild(capChip(item, target === '—' ? '—' : target.toUpperCase()));
        }
        row.append(sourceNode, targets);
        grid.appendChild(row);
      }
      body.appendChild(grid);
    } else {
      const row = document.createElement('div');
      row.className = 'cap-group solo';
      const targets = document.createElement('div');
      targets.className = 'cap-targets';
      for (const item of matched) targets.appendChild(capChip(item, item.label));
      row.appendChild(targets);
      body.appendChild(row);
    }
  }
  if (!shown) {
    const empty = document.createElement('div');
    empty.className = 'cap-empty';
    empty.textContent = onlyAvailable ? '当前没有可用能力' : '没有匹配的能力';
    body.appendChild(empty);
  }
}

function filteredTasks() {
  // 最新任务排最前：新提交的任务只有乐观条目，靠 created_at 与历史任务统一排序。
  return coreFilteredTasks(state.tasks, state.taskFilter, { sortByCreated: true });
}

function renderTasks() {
  const allTasks = [...state.tasks.values()];
  const tasks = filteredTasks();
  const { pageCount, page, shown: visible } = paginate(tasks, state.taskPage);
  state.taskPage = page;
  taskCount.textContent = allTasks.length ? `(${allTasks.length})` : '';
  const running = allTasks.filter((task) => !isTerminal(task)).length;
  tabTaskCount.textContent = running ? String(running) : '';
  tabTaskCount.hidden = running === 0;
  clearCompleted.disabled = !allTasks.some((task) => task.status === 'completed');
  downloadAll.disabled = !allTasks.some((task) => task.status === 'completed');
  const selected = [...state.selected].filter((id) => state.tasks.has(id));
  state.selected = new Set(selected);
  selectedCount.textContent = `已选 ${selected.length} 项`;
  batchBar.hidden = selected.length === 0;
  batchDownload.disabled = !selected.some((id) => state.tasks.get(id).status === 'completed');
  const selectable = visible.filter((task) => isTerminal(task));
  selectAll.checked = selectable.length > 0 && selectable.every((task) => state.selected.has(task.id));
  selectAll.indeterminate = !selectAll.checked && selectable.some((task) => state.selected.has(task.id));

  taskList.innerHTML = '';
  if (!tasks.length) {
    const empty = document.createElement('div');
    empty.className = 'empty-state';
    empty.textContent = '没有符合条件的任务';
    taskList.appendChild(empty);
  }
  taskPager.hidden = pageCount <= 1;
  const limitHint = state.taskTotal > allTasks.length
    ? ` · 仅显示最近 ${allTasks.length} 条，共 ${state.taskTotal} 条`
    : '';
  pageInfo.textContent = `第 ${state.taskPage} / ${pageCount} 页 · 共 ${tasks.length} 条${limitHint}`;
  pagePrev.disabled = state.taskPage <= 1;
  pageNext.disabled = state.taskPage >= pageCount;

  for (const [index, task] of visible.entries()) {
    const view = coreTaskViewModel(task, (state.taskPage - 1) * TASK_PAGE_SIZE + index + 1);
    const row = document.createElement('div');
    row.className = 'task';
    row.dataset.taskId = view.id;

    // 列 1：勾选（只有终态任务可批量操作）
    const checkCell = document.createElement('div');
    if (view.selectable) {
      const check = document.createElement('input');
      check.type = 'checkbox';
      check.className = 'task-check';
      check.checked = state.selected.has(view.id);
      check.title = '选中以批量操作';
      check.onchange = () => {
        if (check.checked) state.selected.add(view.id);
        else state.selected.delete(view.id);
        renderTasks();
      };
      checkCell.appendChild(check);
    }
    row.appendChild(checkCell);

    // 列 2：序号（按当前筛选连续编号，翻页延续）
    const indexCell = document.createElement('div');
    indexCell.className = 'task-index';
    indexCell.textContent = view.number;
    row.appendChild(indexCell);

    // 列 3：文件名 + 转换方向 + 提交时间
    const file = document.createElement('div');
    const name = document.createElement('div');
    name.className = 'task-name';
    name.textContent = view.name;
    name.title = view.name;
    const sub = document.createElement('div');
    sub.className = 'task-sub';
    sub.textContent = view.detail;
    sub.title = view.timeFull;
    file.append(name, sub);
    row.appendChild(file);

    // 列 4：状态
    const statusCell = document.createElement('div');
    const badge = document.createElement('span');
    badge.className = `badge ${view.status}`;
    badge.textContent = view.statusText;
    statusCell.appendChild(badge);
    row.appendChild(statusCell);

    // 列 5：进度条 + 百分比
    const progressCell = document.createElement('div');
    progressCell.className = 'task-progress';
    const progress = document.createElement('div');
    progress.className = `progress ${view.progressState}`;
    const bar = document.createElement('i');
    bar.style.width = `${view.progress}%`;
    progress.appendChild(bar);
    const pct = document.createElement('span');
    pct.className = 'pct';
    pct.textContent = view.progressText;
    progressCell.append(progress, pct);
    row.appendChild(progressCell);

    // 列 6：阶段 / 取消请求 / 错误；一行放不下靠 title 看全文
    const notes = document.createElement('div');
    notes.className = 'task-notes';
    if (view.hasError) notes.classList.add('failed');
    notes.textContent = view.notes;
    notes.title = view.notes;
    row.appendChild(notes);

    // 列 7：操作
    const action = document.createElement('div');
    action.className = 'task-actions';
    if (view.status === 'completed') {
      const button = document.createElement('button');
      button.className = 'btn btn-ghost btn-small';
      button.textContent = '下载';
      button.onclick = async () => {
        try {
          const response = await apiFetch(`/api/tasks/${view.id}/result`);
          if (!response.ok) {
            throw new Error(errorMessage(await response.json().catch(() => ({})), '下载失败'));
          }
          const disposition = response.headers.get('content-disposition') || '';
          const match = disposition.match(/filename\*=UTF-8''([^;]+)/i);
          const resultName = match ? decodeURIComponent(match[1]) : `result_${view.id}`;
          downloadBlob(await response.blob(), resultName);
        } catch (error) {
          toast(error.message, true);
        }
      };
      action.appendChild(button);
    }
    if (view.cancelable) {
      const cancel = document.createElement('button');
      cancel.className = 'btn btn-ghost btn-small';
      cancel.textContent = '取消';
      cancel.title = '请求取消该任务';
      cancel.onclick = () => cancelTask(view.id);
      action.appendChild(cancel);
    }
    if (view.resumable) {
      const resume = document.createElement('button');
      resume.className = 'btn btn-ghost btn-small';
      resume.textContent = '继续';
      resume.title = '从失败处重新执行该任务';
      resume.onclick = () => resumeTask(view.id);
      action.appendChild(resume);
    }
    const remove = document.createElement('button');
    remove.className = 'task-remove';
    remove.textContent = '×';
    remove.title = view.deletable ? '删除任务并回收文件' : '请先取消任务再删除';
    remove.disabled = !view.deletable;
    remove.onclick = () => deleteTask(view.id);
    action.appendChild(remove);
    row.appendChild(action);

    taskList.appendChild(row);
  }
}

function clearPolling() {
  if (state.timer) clearTimeout(state.timer);
  state.timer = null;
  state.pollGeneration += 1;
  if (state.pollController) state.pollController.abort();
  state.pollController = null;
}

function stopPolling() {
  clearPolling();
  renderTargets();  // renderTargets 内部用 state.target 恢复选中
}

async function cancelTask(id) {
  try {
    const response = await apiFetch(`/api/tasks/${id}/cancel`, { method: 'POST' });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(errorMessage(payload, '取消失败'));
    state.tasks.set(id, { ...(state.tasks.get(id) || {}), ...payload });
    renderTasks();
    state.pollFailures = 0;
    clearPolling();
    poll();
  } catch (error) {
    toast(error.message, true);
  }
}

async function resumeTask(id) {
  try {
    const response = await apiFetch(`/api/tasks/${id}/resume`, { method: 'POST' });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(errorMessage(payload, '续传失败'));
    state.tasks.set(id, payload);
    renderTasks();
    state.pollFailures = 0;
    clearPolling();
    poll();
  } catch (error) {
    toast(error.message, true);
  }
}

async function deleteTasks(ids, message) {
  try {
    const response = await apiFetch(`/api/tasks?ids=${encodeURIComponent(ids.join(','))}`, {
      method: 'DELETE',
    });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(errorMessage(payload, message));
    ids.forEach((id) => {
      state.tasks.delete(id);
      state.selected.delete(id);
    });
    state.taskTotal = Math.max(0, state.taskTotal - ids.length);
    renderTasks();
    toast(`已删除 ${payload.deleted} 个任务`);
    state.pollFailures = 0;
  } catch (error) {
    toast(error.message, true);
  }
}

async function deleteTask(id) {
  const task = state.tasks.get(id);
  if (!task || !isTerminal(task)) return;
  if (!(await confirmToast(`删除任务「${task.source_name}」并回收其文件？`))) return;
  deleteTasks([id], '删除失败');
}

async function clearCompletedTasks() {
  const ids = [...state.tasks.entries()]
    .filter(([, task]) => task.status === 'completed')
    .map(([id]) => id);
  if (!ids.length) return;
  if (!(await confirmToast(`清空 ${ids.length} 个已完成任务？结果文件也会被删除。`))) return;
  deleteTasks(ids, '清空失败');
}

async function batchDeleteSelected() {
  const ids = [...state.selected];
  if (!ids.length) return;
  if (!(await confirmToast(`删除选中的 ${ids.length} 个任务？结果文件也会被删除。`))) return;
  deleteTasks(ids, '批量删除失败');
}

function batchDownloadSelected() {
  const ids = [...state.selected].filter((id) => state.tasks.get(id)?.status === 'completed');
  if (ids.length) downloadArchive(ids);
}

function toggleSelectAll() {
  const selectable = filteredTasks().filter((task) => isTerminal(task));
  const allSelected = selectable.every((task) => state.selected.has(task.id));
  selectable.forEach((task) => {
    if (allSelected) state.selected.delete(task.id);
    else state.selected.add(task.id);
  });
  renderTasks();
}

async function poll() {
  const pendingIds = [...state.tasks.entries()]
    .filter(([, task]) => !isTerminal(task))
    .map(([id]) => id);
  if (!pendingIds.length) return stopPolling();
  const generation = state.pollGeneration;
  const controller = new AbortController();
  state.pollController = controller;
  try {
    const response = await apiFetch(
      `/api/tasks?ids=${encodeURIComponent(pendingIds.join(','))}`,
      { signal: controller.signal }
    );
    if (!response.ok) throw new Error(await apiErrorMessage(response, '查询失败'));
    const tasks = await response.json();
    if (generation !== state.pollGeneration) return;

    state.pollFailures = 0;
    const missing = pendingIds.filter((id) => !tasks.some((task) => task.id === id));
    missing.forEach((id) => {
      const previous = state.tasks.get(id) || {};
      state.tasks.set(id, {
        ...previous,
        status: 'failed',
        error: '任务记录已被清理，请重新提交',
        error_code: 'task_purged',
      });
    });
    tasks.forEach((task) => state.tasks.set(task.id, task));
    renderTasks();

    const all = [...state.tasks.values()];
    if (all.every(isTerminal)) {
      stopPolling();
    } else {
      state.timer = setTimeout(poll, POLL_INTERVAL);
    }
  } catch (error) {
    if (error.name === 'AbortError' || controller.signal.aborted) return;
    if (generation !== state.pollGeneration) return;
    state.pollFailures += 1;
    if (state.pollFailures >= MAX_POLL_FAILURES) {
      stopPolling();
      toast('进度查询连续失败，已停止自动刷新，请刷新页面重试', true);
      setHint('进度更新已暂停，请刷新页面重试', true);
      return;
    }
    toast(`获取进度失败：${error.message}`, true);
    state.timer = setTimeout(poll, pollDelay(state.pollFailures));
  } finally {
    if (state.pollController === controller) state.pollController = null;
  }
}

async function startConversion() {
  const target = state.target;
  if (!target || !state.files.length) return;

  const snapshot = [...state.files];
  const form = new FormData();
  snapshot.forEach((file) => form.append('files', file));
  form.append('target_format', target);
  if (target === 'docx' && state.files.some((file) => formatOf(file.name) === 'pdf')) {
    form.append('layout', state.layout || 'flow');
  }
  if (pdfPassword && pdfPassword.value) form.append('password', pdfPassword.value);

  convertBtn.disabled = true;
  setHint('正在提交任务…');
  try {
    const response = await apiFetch('/api/conversions', { method: 'POST', body: form });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      const code = payload && payload.error && payload.error.code;
      if ((code === 'pdf_password_required' || code === 'pdf_password_invalid') && pdfPassword) {
        pdfPassword.focus();
        pdfPassword.select();
      }
      throw new Error(errorMessage(payload, '提交失败'));
    }

    const taskIds = payload.task_ids || [];
    if (pdfPassword) pdfPassword.value = '';
    taskIds.forEach((id, index) => {
      const file = snapshot[index];
      state.tasks.set(id, {
        id,
        source_name: file ? file.name : '未命名文件',
        source_format: file ? formatOf(file.name) : '',
        target_format: target,
        status: 'pending',
        progress: 0,
        created_at: coreNowIso(index),
      });
    });
    state.taskTotal += taskIds.length;
    setHint(`已提交 ${taskIds.length} 个任务`);
    renderTasks();
    state.pollFailures = 0;
    clearPolling();
    poll();
  } catch (error) {
    renderTargets();
    setHint(error.message, true);
    toast(error.message, true);
  }
}

async function downloadArchive(onlyIds = null) {
  const ids = onlyIds || [...state.tasks.values()]
    .filter((task) => task.status === 'completed')
    .map((task) => task.id);
  if (!ids.length) return;
  const batchSize = 50;
  if (ids.length > batchSize) {
    toast(`共 ${ids.length} 个结果，将分 ${Math.ceil(ids.length / batchSize)} 批下载，请允许浏览器保存多个文件`, false);
  }
  try {
    for (let offset = 0, batch = 1; offset < ids.length; offset += batchSize, batch += 1) {
      const response = await apiFetch('/api/tasks/archive', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ task_ids: ids.slice(offset, offset + batchSize) }),
      });
      if (!response.ok) {
        throw new Error(await apiErrorMessage(response, '打包失败'));
      }
      const name = ids.length > batchSize
        ? `converted_files_${batch}.zip`
        : 'converted_files.zip';
      downloadBlob(await response.blob(), name);
    }
  } catch (error) {
    toast(error.message, true);
  }
}

function splitCapabilityView(items) {
  return {
    capabilities: items
      .filter((item) => item.kind === 'conversion')
      .map((item) => ({
        kind: item.kind,
        source: item.source,
        target: item.target,
        label: item.label,
        quality: item.quality,
        available: item.available,
        reason: item.reason,
      })),
    operations: items
      .filter((item) => item.kind === 'operation')
      .map((item) => ({
        operation: item.identifier,
        label: item.label,
        result_name: item.result_name || `${item.identifier}.${item.target}`,
        result_format: item.target,
        min_files: item.min_files,
        max_files: item.max_files,
        available: item.available,
        reason: item.reason,
        category: item.category || '其他',
      })),
    ocr: items.find((item) => item.kind === 'ocr') || null,
  };
}

function renderOcrStatus() {
  const item = state.ocrCapability;
  if (!item) {
    ocrStatusNode.textContent = 'OCR 能力信息不可用，请刷新页面重试';
    ocrStatusNode.className = 'hint error';
    return;
  }
  ocrStatusNode.textContent = item.available
    ? `OCR 能力：${item.label}（可用）`
    : `OCR 暂不可用：${item.reason || '缺少运行时'}`;
  ocrStatusNode.className = item.available ? 'hint' : 'hint error';
}

function renderCapabilityViews() {
  renderSummary();
  renderMatrix();
  renderTargets();
  renderOperations();
  renderOcrStatus();
}

async function restoreTasks() {
  try {
    // 首屏只取最近 200 条；总数由响应头给出，避免反序列化全部历史任务。
    const response = await apiFetch('/api/tasks?limit=200');
    if (!response.ok) {
      throw new Error(await apiErrorMessage(response, '任务列表加载失败'));
    }
    const tasks = await response.json();
    state.taskTotal = Number(response.headers.get('X-Total-Count')) || tasks.length;
    tasks.forEach((task) => state.tasks.set(task.id, task));
    renderTasks();
    if (tasks.some((task) => !isTerminal(task))) poll();
  } catch (error) {
    toast(error.message, true);
  }
}

async function loadCapabilities() {
  try {
    const response = await apiFetch('/api/transformations');
    if (!response.ok) {
      throw new Error(await apiErrorMessage(response, '能力列表加载失败'));
    }
    state.transformations = await response.json();
    const view = splitCapabilityView(state.transformations);
    state.capabilities = view.capabilities;
    state.operations = view.operations;
    state.ocrCapability = view.ocr;
    state.capabilitiesLoaded = true;
    state.capabilitiesError = null;
    renderCapabilityViews();
  } catch (error) {
    state.transformations = [];
    state.capabilities = [];
    state.operations = [];
    state.ocrCapability = null;
    state.capabilitiesLoaded = false;
    state.capabilitiesError = `${error.message}，请刷新页面重试`;
    setHint(state.capabilitiesError, true);
    toast(state.capabilitiesError, true);
    renderCapabilityViews();
  }
}

function activateTab(name) {
  const target = [...document.querySelectorAll('.tab-btn')].find((item) => item.dataset.tab === name);
  if (!target) return false;
  document.querySelectorAll('.tab-btn').forEach((item) => {
    item.classList.toggle('active', item === target);
  });
  document.querySelectorAll('.tab-panel').forEach((panel) => {
    panel.classList.toggle('active', panel.dataset.tab === name);
  });
  return true;
}

document.querySelectorAll('.tab-btn').forEach((button) => {
  button.addEventListener('click', () => activateTab(button.dataset.tab));
});

// ?tab=caps 之类的深链接：便于收藏、分享和截图核对指定页签。
activateTab(new URLSearchParams(location.search).get('tab') || 'convert');

dropzone.addEventListener('click', () => fileInput.click());
fileInput.addEventListener('change', () => {
  addFiles([...fileInput.files]);
  fileInput.value = '';
});
['dragenter', 'dragover'].forEach((event) =>
  dropzone.addEventListener(event, (e) => { e.preventDefault(); dropzone.classList.add('dragover'); })
);
['dragleave', 'drop'].forEach((event) =>
  dropzone.addEventListener(event, (e) => { e.preventDefault(); dropzone.classList.remove('dragover'); })
);
dropzone.addEventListener('drop', (e) => addFiles([...e.dataTransfer.files]));
convertBtn.addEventListener('click', startConversion);
downloadAll.addEventListener('click', () => downloadArchive());
clearCompleted.addEventListener('click', clearCompletedTasks);
batchDelete.addEventListener('click', batchDeleteSelected);
batchDownload.addEventListener('click', batchDownloadSelected);
batchClear.addEventListener('click', () => { state.selected.clear(); renderTasks(); });
selectAll.addEventListener('change', toggleSelectAll);
taskFilter.addEventListener('click', (event) => {
  const button = event.target.closest('.filter-btn');
  if (!button) return;
  state.taskFilter = button.dataset.filter;
  state.taskPage = 1;
  taskFilter.querySelectorAll('.filter-btn').forEach((item) => {
    item.classList.toggle('active', item === button);
  });
  renderTasks();
  revealTaskList();
});
pagePrev.addEventListener('click', () => {
  if (state.taskPage > 1) { state.taskPage -= 1; renderTasks(); revealTaskList(); }
});
pageNext.addEventListener('click', () => {
  state.taskPage += 1;
  renderTasks();
  revealTaskList();
});

// 翻页/切筛选后把任务表拉回视野，省掉「滚到底翻页、再滚回去看」的来回滑动。
function revealTaskList() {
  const table = document.querySelector('.task-table');
  if (!table) return;
  const top = table.getBoundingClientRect().top + window.scrollY - 66;
  if (Math.abs(window.scrollY - top) < 4) return;
  window.scrollTo({ top, behavior: 'smooth' });
}
function renderOperations() {
  operationSelect.innerHTML = '';
  if (!state.operations.length) {
    operationSelect.appendChild(new Option('操作列表加载失败', ''));
    operationSelect.disabled = true;
    updateOperationHint();
    return;
  }
  const order = ['页面与版面', '图片处理', '压缩与归档', '安全与表单', '数据抽取', '比较与分析', '其他'];
  const groups = new Map();
  for (const item of state.operations) {
    const key = item.category || '其他';
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(item);
  }
  const names = [...order.filter((name) => groups.has(name)),
    ...[...groups.keys()].filter((name) => !order.includes(name))];
  for (const name of names) {
    const group = document.createElement('optgroup');
    group.label = name;
    for (const item of groups.get(name)) {
      const range = item.max_files ? `${item.min_files}–${item.max_files}` : `${item.min_files}+`;
      const option = new Option(`${item.label}（${range} 个文件）`, item.operation);
      option.disabled = !item.available;
      group.appendChild(option);
    }
    operationSelect.appendChild(group);
  }
  const first = [...operationSelect.options].find((option) => !option.disabled && option.value);
  if (first) operationSelect.value = first.value;
  operationSelect.disabled = !first;
  updateOperationHint();
}

let renderedOperation = '';

function renderOperationParams() {
  // 重渲染（切换 action）时保留用户已经填过的值，只换可见性
  const previous = {};
  if (renderedOperation === operationSelect.value) {
    for (const input of operationParams.querySelectorAll('[data-key]')) {
      previous[input.dataset.key] = input.value;
    }
  }
  renderedOperation = operationSelect.value;
  operationParams.innerHTML = '';
  const all = OPERATION_FIELDS[operationSelect.value] || [];
  const fields = all.filter((field) => fieldApplies(field, all, previous));
  operationParams.hidden = !operationSelect.value;
  if (!all.length) {
    if (operationSelect.value) {
      const hint = document.createElement('span');
      hint.className = 'hint';
      hint.textContent = '该操作无需额外参数';
      operationParams.appendChild(hint);
    }
    return;
  }
  for (const field of fields) {
    const label = document.createElement('label');
    label.className = 'param-field';
    label.append(document.createTextNode(field.label));
    let input;
    if (field.type === 'select') {
      input = document.createElement('select');
      for (const [value, text] of field.options) {
        input.appendChild(new Option(text, value));
      }
      input.value = previous[field.key] ?? field.default;
      // 切换分流参数（如 action）后立刻只显示相关字段，避免十几个输入框堆在一起
      input.addEventListener('change', () => renderOperationParams());
    } else {
      input = document.createElement('input');
      input.type = field.type;
      input.value = previous[field.key] ?? field.default;
      if (field.min !== undefined) input.min = field.min;
      if (field.max !== undefined) input.max = field.max;
    }
    input.dataset.key = field.key;
    label.appendChild(input);
    operationParams.appendChild(label);
  }
}

/**
 * 字段是否与当前选择相关：带 showWhen 的字段只在指定分流值下出现。
 * 隐藏字段不提交（收集参数只读已渲染的输入），因此后端仍按默认值处理。
 * previous 是重渲染前抓下来的已填值，切换 action 后据此判断该显示哪些字段。
 */
function fieldApplies(field, all, previous) {
  if (!field.showWhen) return true;
  const driver = all.find((entry) => entry.key === field.showWhen.key);
  if (!driver) return true;
  const value = previous[field.showWhen.key] ?? driver.default;
  return field.showWhen.values.includes(value);
}

function updateOperationHint() {
  renderOperationParams();
  const item = state.operations.find((entry) => entry.operation === operationSelect.value);
  if (!item) {
    operationHint.textContent = state.operations.length
      ? '当前没有可用操作'
      : '操作列表加载失败，请刷新页面重试';
    operationHint.className = 'hint error';
    operationRun.disabled = true;
    return;
  }
  if (!item.available) {
    operationHint.textContent = item.reason || '该操作当前不可用';
    operationHint.className = 'hint error';
    operationRun.disabled = true;
    return;
  }
  const count = state.operationFiles.length;
  const range = item.max_files ? `${item.min_files}–${item.max_files}` : `至少 ${item.min_files}`;
  const valid = count >= item.min_files
    && (item.max_files === null || count <= item.max_files);
  operationHint.textContent = `${item.label}：需要 ${range} 个文件，当前 ${count} 个`;
  operationHint.className = 'hint';
  operationRun.disabled = !valid;
}

function setOperationFiles(incoming) {
  state.operationFiles = [...incoming];
  const names = state.operationFiles.map((file) => file.name).join('、');
  const summary = names.length > 80 ? `${names.slice(0, 80)}…` : names;
  operationFilesLabel.textContent = state.operationFiles.length
    ? `已选择 ${state.operationFiles.length} 个文件：${summary}`
    : '尚未选择文件';
  updateOperationHint();
}

function parseFileKey(file) {
  return `${file.name}:${file.size}:${file.lastModified}`;
}

function renderUnderstandTarget() {
  if (!state.parseFile) {
    understandTarget.textContent = '未选择文件（仅解析这一个文件，与「格式转换」的批量列表无关）';
    understandTarget.className = 'hint';
    return;
  }
  const stale = state.understanding && state.understanding.source_key !== parseFileKey(state.parseFile);
  understandTarget.textContent = stale
    ? `待解析：${state.parseFile.name}（下方结果属于另一个文件，请重新解析）`
    : `待解析：${state.parseFile.name}`;
  understandTarget.className = stale ? 'hint error' : 'hint';
}

function resetUnderstanding(message) {
  state.understanding = null;
  understandExport.disabled = true;
  understandExportMd.disabled = true;
  understandExportDocx.disabled = true;
  understandResult.textContent = message || '尚未解析';
  renderUnderstandTarget();
}

function setUnderstandFile(file) {
  state.parseFile = file || null;
  // 换文件必然让旧结果失效：不清空就会出现「解析 A、下载到 B 的内容」。
  resetUnderstanding();
}

async function understandDocument() {
  const file = state.parseFile;
  if (!file) {
    toast('请先选择要解析的文件', true);
    understandFile.click();
    return;
  }
  if (!['pdf', 'docx'].includes(formatOf(file.name))) {
    toast('文档解析支持 PDF 与 DOCX', true);
    return;
  }
  const form = new FormData();
  form.append('files', file);
  const sourceKey = parseFileKey(file);
  const stale = state.understanding;
  state.understanding = null;
  understandExport.disabled = true;
  understandExportMd.disabled = true;
  understandExportDocx.disabled = true;
  understandBtn.disabled = true;
  understandResult.textContent = `正在解析 ${file.name}…`;
  try {
    const response = await apiFetch('/api/understand', { method: 'POST', body: form });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(errorMessage(payload, '解析失败'));
    // 解析期间用户可能又换了文件：此时结果已不对应当前选择，直接丢弃，避免串内容。
    if (!state.parseFile || parseFileKey(state.parseFile) !== sourceKey) {
      understandResult.textContent = '文件已更换，本次解析结果已丢弃，请重新解析';
      renderUnderstandTarget();
      return;
    }
    const lines = [
      payload.summary,
      `解析后端：${payload.provider}`,
      ...(payload.warnings || []).map((item) => `提示：${item}`),
      ...(payload.insights || []).slice(0, 12).map((item) => {
        const prefix = item.key ? `${item.key}: ` : '';
        const note = item.note ? ` — ${item.note}` : '';
        return `[${item.kind}] ${prefix}${item.text}${note}`;
      }),
    ];
    understandResult.textContent = lines.join('\n');
    state.understanding = { ...payload, source_name: file.name, source_key: sourceKey };
    understandExport.disabled = false;
    understandExportMd.disabled = false;
    understandExportDocx.disabled = false;
    renderUnderstandTarget();
  } catch (error) {
    state.understanding = stale && stale.source_key === sourceKey ? stale : null;
    understandExport.disabled = !state.understanding;
    understandExportMd.disabled = !state.understanding;
    understandExportDocx.disabled = !state.understanding;
    understandResult.textContent = `解析失败：${error.message}`;
    toast(error.message, true);
  } finally {
    understandBtn.disabled = false;
  }
}

function understandingIsCurrent() {
  if (!state.understanding) { toast('请先解析文档', true); return false; }
  if (!state.parseFile) { toast('请先选择要解析的文件', true); return false; }
  if (state.understanding.source_key !== parseFileKey(state.parseFile)) {
    toast('当前结果是另一个文件的，请重新解析后再导出', true);
    renderUnderstandTarget();
    return false;
  }
  return true;
}

function insightLabel(kind) {
  return { table: '表格区域', formula: '疑似公式', image: '图像区域' }[kind] || kind;
}

function insightsToMarkdown() {
  const payload = state.understanding;
  const notes = understandNotes.value.trim();
  const lines = [`# ${payload.source_name || '文档解析结果'}`, ''];
  lines.push(`> 解析后端：${payload.provider} · ${payload.summary}`, '');
  for (const item of payload.insights || []) {
    const page = `第 ${item.page + 1} 页`;
    if (item.key && item.value) {
      lines.push(`- **${item.key}**：${item.value}（${page}）`);
    } else if (item.kind === 'title') {
      lines.push(`## ${item.text}`);
    } else if (item.kind === 'section') {
      lines.push(`### ${item.text}`);
    } else if (['table', 'formula', 'image'].includes(item.kind)) {
      lines.push(`> [${insightLabel(item.kind)}] ${item.text}（${page}）${item.note ? ` — ${item.note}` : ''}`);
    } else if (item.text) {
      lines.push(`${item.text}（${page}）`);
    }
  }
  if ((payload.warnings || []).length) {
    lines.push('', '## 提示', ...payload.warnings.map((item) => `- ${item}`));
  }
  if (notes) {
    lines.push('', '## 校对备注', ...notes.split('\n'));
  }
  return lines.join('\n') + '\n';
}

function exportUnderstandingMarkdown() {
  if (!understandingIsCurrent()) return;
  const name = `${state.understanding.source_name || '文档解析'}_解析.md`;
  downloadBlob(new Blob([insightsToMarkdown()], { type: 'text/markdown;charset=utf-8' }), name);
  toast('Markdown 已导出');
}

async function exportUnderstandingDocx() {
  if (!understandingIsCurrent()) return;
  understandExportDocx.disabled = true;
  try {
    const response = await apiFetch('/api/understand/export', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        insights: state.understanding.insights || [],
        review_notes: understandNotes.value.trim(),
        source_name: state.understanding.source_name || '文档解析',
      }),
    });
    if (!response.ok) throw new Error(await apiErrorMessage(response, '导出 Word 失败'));
    const disposition = response.headers.get('content-disposition') || '';
    const match = disposition.match(/filename\*=UTF-8''([^;]+)/i);
    const name = match ? decodeURIComponent(match[1]) : '解析结果.docx';
    downloadBlob(await response.blob(), name);
    toast('Word 已导出');
  } catch (error) {
    toast(error.message, true);
  } finally {
    understandExportDocx.disabled = false;
  }
}

function exportUnderstanding() {
  if (!understandingIsCurrent()) return;
  const output = {
    ...state.understanding,
    review_notes: understandNotes.value.trim(),
    reviewed_at: new Date().toISOString(),
  };
  downloadBlob(
    new Blob([JSON.stringify(output, null, 2)], { type: 'application/json' }),
    'understanding.json'
  );
  toast('校对结果已导出');
}

async function runOperation() {
  const operation = operationSelect.value;
  if (!operation || !state.operationFiles.length) return;

  const form = new FormData();
  state.operationFiles.forEach((file) => form.append('files', file));
  form.append('operation', operation);
  operationParams.querySelectorAll('input, select').forEach((input) => {
    form.append(input.dataset.key, input.value);
  });
  operationRun.disabled = true;

  try {
    const response = await apiFetch('/api/operations', { method: 'POST', body: form });
    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      throw new Error(errorMessage(payload, `执行失败 (${response.status})`));
    }
    const item = state.operations.find((entry) => entry.operation === operation);
    downloadBlob(
      await response.blob(),
      item ? item.result_name : 'result.bin'
    );
    toast('操作完成，已开始下载');
    updateOperationHint();
  } catch (error) {
    const message = error instanceof TypeError
      ? '无法连接本地服务，请确认程序仍在运行，然后刷新页面重试'
      : error.message;
    updateOperationHint();
    // 错误提示写在 updateOperationHint 之后，避免被其重置覆盖。
    operationHint.textContent = message;
    operationHint.className = 'hint error';
    toast(message, true);
  }
}

$('cap-search').addEventListener('input', renderMatrix);
$('cap-only-available').addEventListener('change', renderMatrix);
operationPick.addEventListener('click', () => operationInput.click());
operationInput.addEventListener('change', () => {
  setOperationFiles([...operationInput.files]);
  operationInput.value = '';
});
operationSelect.addEventListener('change', updateOperationHint);
operationRun.addEventListener('click', runOperation);
understandBtn.addEventListener('click', understandDocument);
understandExport.addEventListener('click', exportUnderstanding);
understandPick.addEventListener('click', () => understandFile.click());
understandFile.addEventListener('change', () => {
  const picked = understandFile.files && understandFile.files[0];
  understandFile.value = '';
  if (picked) setUnderstandFile(picked);
});
understandExportMd.addEventListener('click', exportUnderstandingMarkdown);
understandExportDocx.addEventListener('click', exportUnderstandingDocx);

document.addEventListener('visibilitychange', () => {
  if (document.hidden) {
    clearPolling();
    return;
  }
  const pending = [...state.tasks.values()].some((task) => !isTerminal(task));
  if (pending && !state.timer) {
    state.pollFailures = 0;
    poll();
  }
});
window.addEventListener('pagehide', clearPolling);

bootstrap();
