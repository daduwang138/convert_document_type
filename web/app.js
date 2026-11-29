const ALIASES = { jpeg: 'jpg', tif: 'tiff', htm: 'html', text: 'txt', markdown: 'md' };
const QUALITY = {
  lossless: '无损',
  high: '高保真',
  best_effort: '尽力还原',
};
const KIND_LABEL = {
  conversion: '格式转换',
  operation: '文档操作',
  ocr: 'OCR',
  understanding: '文档解析',
};
const STATUS = {
  pending: '等待中',
  running: '转换中',
  completed: '已完成',
  failed: '失败',
  expired: '结果已过期',
};
const MAX_POLL_FAILURES = 8;
const MAX_POLL_DELAY = 8000;
const TASK_PAGE_SIZE = 5;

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
  tasks: new Map(),
  selected: new Set(),
  taskFilter: 'all',
  taskPage: 1,
  timer: null,
  pollFailures: 0,
  pollController: null,
  pollGeneration: 0,
  understanding: null,
};

const $ = (id) => document.getElementById(id);
const dropzone = $('dropzone');
const fileInput = $('file-input');
const fileList = $('file-list');
const targetSelect = $('target-select');
const targetInfo = $('target-info');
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

const isTerminal = (task) => ['completed', 'failed', 'expired'].includes(task.status);

function formatOf(name) {
  const ext = name.split('.').pop().toLowerCase();
  return ALIASES[ext] || ext;
}

function pollDelay(failures) {
  return Math.min(800 * (2 ** failures), MAX_POLL_DELAY);
}

function humanSize(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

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

/* 自绘确认条：替代 window.confirm，桌面壳(pywebview)里原生对话框不可用。 */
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

function errorMessage(payload, fallback) {
  const detail = payload && payload.detail ? payload.detail : fallback;
  const code = payload && payload.error && payload.error.code;
  return code ? `${detail}（${code}）` : detail;
}

async function apiErrorMessage(response, fallback) {
  const payload = await response.json().catch(() => ({}));
  if (response.status === 401) {
    return '未授权或 token 已失效，请用 ?token=xxx 重新打开页面';
  }
  return errorMessage(payload, fallback);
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

function renderTargetInfo() {
  const target = state.target;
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
}

targetSelect.addEventListener('change', () => {
  state.target = targetSelect.value;
  renderTargetInfo();
  setHint('');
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

const IMAGE_FORMATS = new Set(['png', 'jpg', 'jpeg', 'bmp', 'tiff', 'tif', 'webp', 'gif']);
const SOURCE_ORDER = ['图片', 'HEIC', 'PDF', 'DOCX', 'DOC', 'ODT', 'RTF', 'MD', 'TXT', 'HTML', 'XLSX', 'XLS', 'CSV', 'JSON', 'PPT', 'PPTX'];
const TARGET_ORDER = ['PDF', 'DOCX', 'DOC', 'XLSX', 'XLS', 'PPTX', 'PPT', 'PNG', 'JPG', 'BMP', 'TIFF', 'WEBP', 'GIF', 'TXT', 'MD', 'HTML', 'CSV', 'JSON'];

function capFamily(source) {
  return IMAGE_FORMATS.has(source) ? '图片' : (source || '其他').toUpperCase();
}

function rankOf(list, value) {
  const index = list.indexOf(value);
  return index === -1 ? list.length : index;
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
      // 同一格式族的源合并成一行，按目标去重，避免 PNG/JPG/BMP 各占一行。
      const byFamily = new Map();
      for (const item of matched) {
        const family = capFamily(item.source);
        if (!byFamily.has(family)) byFamily.set(family, new Map());
        const targets = byFamily.get(family);
        const key = item.target || '—';
        const previous = targets.get(key);
        if (!previous || (!previous.available && item.available)) targets.set(key, item);
      }
      const families = [...byFamily.keys()].sort(
        (a, b) => rankOf(SOURCE_ORDER, a) - rankOf(SOURCE_ORDER, b) || a.localeCompare(b)
      );
      const grid = document.createElement('div');
      grid.className = 'cap-grid';
      for (const family of families) {
        const targetMap = byFamily.get(family);
        const row = document.createElement('div');
        row.className = 'cap-group';
        const sourceNode = document.createElement('div');
        sourceNode.className = 'cap-source';
        sourceNode.textContent = family;
        const targets = document.createElement('div');
        targets.className = 'cap-targets';
        const entries = [...targetMap.entries()].sort(
          ([a], [b]) => rankOf(TARGET_ORDER, a.toUpperCase()) - rankOf(TARGET_ORDER, b.toUpperCase())
            || a.localeCompare(b)
        );
        for (const [target, item] of entries) {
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
  const all = [...state.tasks.values()];
  if (state.taskFilter === 'active') return all.filter((task) => !isTerminal(task));
  if (state.taskFilter === 'completed') return all.filter((task) => task.status === 'completed');
  if (state.taskFilter === 'failed') return all.filter((task) => task.status === 'failed' || task.status === 'expired');
  return all;
}

function renderTasks() {
  const allTasks = [...state.tasks.values()];
  const tasks = filteredTasks();
  const pageCount = Math.max(1, Math.ceil(tasks.length / TASK_PAGE_SIZE));
  state.taskPage = Math.min(Math.max(1, state.taskPage), pageCount);
  const start = (state.taskPage - 1) * TASK_PAGE_SIZE;
  const visible = tasks.slice(start, start + TASK_PAGE_SIZE);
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
  pageInfo.textContent = `第 ${state.taskPage} / ${pageCount} 页 · 共 ${tasks.length} 条`;
  pagePrev.disabled = state.taskPage <= 1;
  pageNext.disabled = state.taskPage >= pageCount;

  for (const task of visible) {
    const card = document.createElement('div');
    card.className = 'task';

    if (isTerminal(task)) {
      const check = document.createElement('input');
      check.type = 'checkbox';
      check.className = 'task-check';
      check.checked = state.selected.has(task.id);
      check.title = '选中以批量操作';
      check.onchange = () => {
        if (check.checked) state.selected.add(task.id);
        else state.selected.delete(task.id);
        renderTasks();
      };
      card.appendChild(check);
    }

    const remove = document.createElement('button');
    remove.className = 'task-remove';
    remove.textContent = '×';
    remove.title = isTerminal(task) ? '删除任务并回收文件' : '请先取消任务再删除';
    remove.disabled = !isTerminal(task);
    remove.onclick = () => deleteTask(task.id);
    card.appendChild(remove);

    const info = document.createElement('div');
    const name = document.createElement('div');
    name.className = 'task-name';
    name.textContent = task.source_name;
    const meta = document.createElement('div');
    meta.className = 'task-meta';
    const badge = document.createElement('span');
    badge.className = `badge ${task.status}`;
    badge.textContent = STATUS[task.status] || task.status;
    meta.appendChild(badge);
    meta.append(` ${task.source_format} → ${task.target_format} · ${task.progress}%`);
    if (task.current_stage) {
      meta.append(` · 阶段：${task.current_stage}`);
    }
    if (task.stages && task.stages.length) {
      const done = task.stages.filter((stage) => stage.status === 'completed').length;
      meta.append(` · 阶段 ${done}/${task.stages.length}`);
    }
    if (task.cancel_requested) {
      meta.append(' · 已请求取消');
    }
    if (task.error) {
      const error = document.createElement('span');
      error.className = 'failed';
      const codePrefix = task.error_code ? `[${task.error_code}] ` : '';
      error.textContent = ` ${codePrefix}${task.error}`;
      error.title = `${codePrefix}${task.error}`;
      meta.appendChild(error);
    }
    info.append(name, meta);

    const action = document.createElement('div');
    if (task.status === 'completed') {
      const button = document.createElement('button');
      button.className = 'btn btn-ghost btn-small';
      button.textContent = '下载';
      button.onclick = async () => {
        try {
          const response = await apiFetch(`/api/tasks/${task.id}/result`);
          if (!response.ok) {
            throw new Error(errorMessage(await response.json().catch(() => ({})), '下载失败'));
          }
          const disposition = response.headers.get('content-disposition') || '';
          const match = disposition.match(/filename\*=UTF-8''([^;]+)/i);
          const name = match ? decodeURIComponent(match[1]) : `result_${task.id}`;
          downloadBlob(await response.blob(), name);
        } catch (error) {
          toast(error.message, true);
        }
      };
      action.appendChild(button);
    }
    if (!isTerminal(task) && !task.cancel_requested) {
      const cancel = document.createElement('button');
      cancel.className = 'btn btn-ghost btn-small';
      cancel.textContent = '取消';
      cancel.title = '请求取消该任务';
      cancel.onclick = () => cancelTask(task.id);
      action.appendChild(cancel);
    }
    if (task.resumable) {
      const resume = document.createElement('button');
      resume.className = 'btn btn-ghost btn-small';
      resume.textContent = '继续';
      resume.title = '从失败处重新执行该任务';
      resume.onclick = () => resumeTask(task.id);
      action.appendChild(resume);
    }
    const progress = document.createElement('div');
    const failedLike = task.status === 'failed' || task.status === 'expired';
    progress.className = `progress ${task.status === 'completed' ? 'done' : failedLike ? 'fail' : ''}`;
    const bar = document.createElement('i');
    bar.style.width = `${task.progress}%`;
    progress.appendChild(bar);

    card.append(info, action, progress);
    taskList.appendChild(card);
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
      state.timer = setTimeout(poll, 800);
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

  convertBtn.disabled = true;
  setHint('正在提交任务…');
  try {
    const response = await apiFetch('/api/conversions', { method: 'POST', body: form });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(errorMessage(payload, '提交失败'));

    const taskIds = payload.task_ids || [];
    taskIds.forEach((id, index) => {
      const file = snapshot[index];
      state.tasks.set(id, {
        id,
        source_name: file ? file.name : '未命名文件',
        source_format: file ? formatOf(file.name) : '',
        target_format: target,
        status: 'pending',
        progress: 0,
      });
    });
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
    const response = await apiFetch('/api/tasks');
    if (!response.ok) {
      throw new Error(await apiErrorMessage(response, '任务列表加载失败'));
    }
    const tasks = await response.json();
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

document.querySelectorAll('.tab-btn').forEach((button) => {
  button.addEventListener('click', () => {
    document.querySelectorAll('.tab-btn').forEach((item) => {
      item.classList.toggle('active', item === button);
    });
    document.querySelectorAll('.tab-panel').forEach((panel) => {
      panel.classList.toggle('active', panel.dataset.tab === button.dataset.tab);
    });
  });
});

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
});
pagePrev.addEventListener('click', () => {
  if (state.taskPage > 1) { state.taskPage -= 1; renderTasks(); }
});
pageNext.addEventListener('click', () => {
  state.taskPage += 1;
  renderTasks();
});
function renderOperations() {
  operationSelect.innerHTML = '';
  if (!state.operations.length) {
    operationSelect.appendChild(new Option('操作列表加载失败', ''));
    operationSelect.disabled = true;
    updateOperationHint();
    return;
  }
  const order = ['页面与版面', '压缩与归档', '安全与表单', '数据抽取', '比较与分析', '其他'];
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

function renderOperationParams() {
  operationParams.innerHTML = '';
  const fields = OPERATION_FIELDS[operationSelect.value] || [];
  operationParams.hidden = !operationSelect.value;
  if (!fields.length) {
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
      input.value = field.default;
    } else {
      input = document.createElement('input');
      input.type = field.type;
      input.value = field.default;
      if (field.min !== undefined) input.min = field.min;
      if (field.max !== undefined) input.max = field.max;
    }
    input.dataset.key = field.key;
    label.appendChild(input);
    operationParams.appendChild(label);
  }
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

async function understandDocument() {
  const file = state.files[0];
  if (!file) {
    toast('请先选择文件', true);
    return;
  }
  if (!['pdf', 'docx'].includes(formatOf(file.name))) {
    toast('文档解析支持 PDF 与 DOCX', true);
    return;
  }
  const form = new FormData();
  form.append('files', file);
  state.understanding = null;
  understandExport.disabled = true;
  understandExportMd.disabled = true;
  understandExportDocx.disabled = true;
  understandBtn.disabled = true;
  understandResult.textContent = '正在解析…';
  try {
    const response = await apiFetch('/api/understand', { method: 'POST', body: form });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(errorMessage(payload, '解析失败'));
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
    state.understanding = { ...payload, source_name: file.name };
    understandExport.disabled = false;
    understandExportMd.disabled = false;
    understandExportDocx.disabled = false;
  } catch (error) {
    state.understanding = null;
    understandExport.disabled = true;
    understandExportMd.disabled = true;
    understandExportDocx.disabled = true;
    understandResult.textContent = `解析失败：${error.message}`;
    toast(error.message, true);
  } finally {
    understandBtn.disabled = false;
  }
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
  if (!state.understanding) { toast('请先解析文档', true); return; }
  const name = `${state.understanding.source_name || '文档解析'}_解析.md`;
  downloadBlob(new Blob([insightsToMarkdown()], { type: 'text/markdown;charset=utf-8' }), name);
  toast('Markdown 已导出');
}

async function exportUnderstandingDocx() {
  if (!state.understanding) { toast('请先解析文档', true); return; }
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
  if (!state.understanding) {
    toast('请先解析文档', true);
    return;
  }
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

restoreTasks();
loadCapabilities();
