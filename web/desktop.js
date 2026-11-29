/* 桌面版前端：与 index.html 共用后端 API，布局为原生应用风格。 */
const $ = (id) => document.getElementById(id);
const TASK_PAGE_SIZE = 5;
const TERMINAL = ['completed', 'failed', 'expired'];
const STATUS_TEXT = { pending: '等待中', running: '转换中', completed: '已完成', failed: '失败', expired: '已过期' };
const STATUS_CLASS = { pending: 'pending', running: 'running', completed: 'done', failed: 'failed', expired: 'expired' };
const QUALITY_TEXT = { lossless: '无损', high: '高保真', best_effort: '尽力还原' };
const ALIASES = { jpeg: 'jpg', tif: 'tiff', htm: 'html', text: 'txt', markdown: 'md' };
const MAX_POLL_FAILURES = 8;
const MAX_POLL_DELAY = 8000;

const state = {
  capabilities: [], files: [], target: '', tasks: new Map(),
  selected: new Set(), filter: 'all', page: 1, ops: [], opFiles: [],
  understanding: null, understandingFile: null, timer: null, generation: 0, pollFailures: 0,
};

function formatOf(name) {
  const ext = name.split('.').pop().toLowerCase();
  return ALIASES[ext] || ext;
}
/* 等待 pywebview 注入 js_api（通常 200~300ms）；超时视为浏览器环境，走 HTTP。 */
function waitForBridge(ms = 3000) {
  return new Promise((resolve) => {
    const started = Date.now();
    (function poll() {
      const api = window.pywebview && window.pywebview.api;
      if (api && api.request) { resolve(api); return; }
      if (Date.now() - started >= ms) { resolve(null); return; }
      setTimeout(poll, 50);
    })();
  });
}
async function apiFetch(url, options = {}) {
  const api = await waitForBridge();
  if (api) return bridgeFetch(api, url, options);
  const token = new URLSearchParams(location.search).get('token');
  const headers = new Headers(options.headers || {});
  if (token) headers.set('Authorization', `Bearer ${token}`);
  return fetch(url, { ...options, headers });
}

/* ---- 桌面壳（pywebview）进程内调用：不走 HTTP，不开端口 ----
   桌面版里 window.pywebview.api.request() 直接到 Python，Python 进程内驱动 ASGI 应用。
   这里返回一个与 fetch Response 兼容的对象（ok/status/json/blob/headers），
   让其余调用点无需区分「浏览器版走 HTTP」还是「桌面版走桥」。 */
function bridgeFetch(api, url, options) {
  return (async () => {
    const method = (options.method || 'GET').toUpperCase();
    const headers = new Headers(options.headers || {});
    let body = null;
    let contentType = headers.get('content-type');
    const raw = options.body;
    if (raw == null) {
      body = null;
    } else if (typeof raw === 'string') {
      body = await bytesToB64(new TextEncoder().encode(raw));
      contentType = contentType || 'text/plain;charset=utf-8';
    } else if (raw instanceof FormData) {
      // multipart：由浏览器编码成字节再过桥，boundary 从头里取
      const resp = new Response(raw);
      contentType = resp.headers.get('content-type');
      body = await bytesToB64(new Uint8Array(await resp.arrayBuffer()));
    } else if (raw instanceof Blob || raw instanceof ArrayBuffer || ArrayBuffer.isView(raw)) {
      const blob = raw instanceof Blob ? raw : new Blob([raw]);
      body = await bytesToB64(new Uint8Array(await blob.arrayBuffer()));
    } else {
      body = await bytesToB64(new TextEncoder().encode(JSON.stringify(raw)));
      contentType = contentType || 'application/json';
    }
    const payload = await api.request(method, url, body, contentType);
    if (payload && payload.error && payload.status === 500) {
      return new Response(JSON.stringify({ detail: payload.error }), { status: 500, headers: { 'content-type': 'application/json' } });
    }
    const bytes = payload.b64 ? b64ToBytes(payload.b64) : new Uint8Array();
    const respHeaders = new Headers(payload.headers || {});
    const hasJson = payload.json !== undefined;
    const jsonText = hasJson ? JSON.stringify(payload.json) : null;
    const data = hasJson ? new TextEncoder().encode(jsonText) : bytes;
    return new Response(data, { status: payload.status, headers: respHeaders });
  })();
}
function bytesToB64(bytes) {
  return new Promise((resolve) => {
    const blob = new Blob([bytes]);
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(',')[1] || '');
    reader.readAsDataURL(blob);
  });
}
function b64ToBytes(b64) {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) out[i] = bin.charCodeAt(i);
  return out;
}
async function apiJson(url, options) {
  const response = await apiFetch(url, options);
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.detail?.message || payload.detail || `请求失败 (${response.status})`);
  return payload;
}
function formatSize(bytes) {
  if (!bytes && bytes !== 0) return '—';
  return bytes < 1048576 ? `${Math.round(bytes / 1024)} KB` : `${(bytes / 1048576).toFixed(1)} MB`;
}
function isTerminal(task) { return TERMINAL.includes(task.status); }
function escapeHtml(value) {
  return String(value).replace(/[&<>"']/g, (ch) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]
  ));
}

/* 延迟回收 objectURL：立即 revoke 会让 WebView2 里的大文件下载中断。 */
function saveBlob(blob, name) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}
function filenameOf(response, fallback) {
  const disposition = response.headers.get('content-disposition') || '';
  const match = disposition.match(/filename\*=UTF-8''([^;]+)/i);
  return match ? decodeURIComponent(match[1]) : fallback;
}

function navigate(view) {
  document.querySelectorAll('.nav-item').forEach((n) => n.classList.toggle('active', n.dataset.view === view));
  const names = { convert: ['格式转换', '拖入文件，选择目标格式'], ops: ['文档操作', '页面级操作与批量处理'], parse: ['文档解析', '结构化解析与校对导出'], tasks: ['任务队列', '所有转换任务'], caps: ['能力与保真度', '当前环境可用能力'] };
  for (const key of ['convert', 'ops', 'parse', 'caps']) {
    $(`view-${key}`).style.display = key === view ? 'grid' : 'none';
  }
  // 任务队列复用转换视图，滚到任务区
  if (view === 'tasks') { $('view-convert').style.display = 'grid'; $('task-table').scrollIntoView({ behavior: 'smooth', block: 'start' }); }
  $('view-title').textContent = (names[view] || names.convert)[0];
  $('view-sub').textContent = (names[view] || names.convert)[1];
}

async function loadCapabilities() {
  try {
    state.capabilities = await apiJson('/api/transformations');
    const conversions = state.capabilities.filter((c) => c.kind === 'conversion');
    const ops = state.capabilities.filter((c) => c.kind === 'operation');
    state.ops = ops;
    $('info-caps').textContent = `${conversions.length} 转换 · ${ops.length} 操作`;
    $('s-conversions').textContent = `${conversions.length} 条转换`;
    $('s-operations').textContent = `${ops.length} 项操作`;
    $('nav-ops-count').textContent = ops.length;
    const ocr = state.capabilities.find((c) => c.kind === 'ocr');
    const text = ocr && ocr.available ? (ocr.label || 'OCR 可用') : (ocr?.reason || 'OCR 不可用');
    $('info-ocr').textContent = text;
    $('foot-ocr').textContent = `OCR：${text}`;
    $('foot-service').textContent = '服务已连接';
    $('s-service').textContent = `本地服务 · ${location.host}`;
    renderTargets();
    renderOps();
  } catch (error) {
    reportDiag(`loadCapabilities_failed ${error && error.stack ? error.stack : error}`);
    $('info-caps').textContent = '能力加载失败';
    $('s-service').textContent = '服务连接失败';
    $('foot-service').textContent = '服务连接失败';
  }
}

/* 目标格式按全部文件的交集计算，混合格式批量不会提交到不支持的组合。 */
function renderTargets() {
  const select = $('target-select');
  select.innerHTML = '';
  if (!state.files.length) {
    select.appendChild(new Option('请先添加文件', ''));
    select.disabled = true;
    state.target = '';
    $('convert-btn').disabled = true;
    return;
  }
  const sources = [...new Set(state.files.map((file) => formatOf(file.name)))];
  const conversions = state.capabilities.filter((c) => c.kind === 'conversion' && c.available);
  const targets = [...new Set(conversions.map((c) => c.target))]
    .filter((target) => sources.every((source) =>
      conversions.some((c) => c.target === target && c.source === source)))
    .sort();
  if (!targets.length) {
    select.appendChild(new Option('该文件组合无可用转换', ''));
    select.disabled = true;
    state.target = '';
    $('convert-btn').disabled = true;
    return;
  }
  for (const target of targets) select.appendChild(new Option(target.toUpperCase(), target));
  select.disabled = false;
  state.target = targets.includes(state.target) ? state.target : targets[0];
  select.value = state.target;
  renderTargetInfo();
  $('convert-btn').disabled = false;
}

function renderTargetInfo() {
  const source = state.files[0] ? formatOf(state.files[0].name) : '';
  const item = state.capabilities.find((c) => c.kind === 'conversion' && c.source === source && c.target === state.target);
  const box = $('target-info');
  if (!item) { box.style.display = 'none'; return; }
  box.style.display = 'flex';
  $('target-detail').textContent = `${item.label} · ${QUALITY_TEXT[item.quality] || item.quality || ''}`;
}

function setFiles(files) {
  state.files = [...files];
  const list = $('file-list');
  list.innerHTML = '';
  for (const [index, file] of state.files.entries()) {
    const row = document.createElement('div');
    row.className = 'file-row';
    const ext = document.createElement('span'); ext.className = 'file-ext'; ext.textContent = formatOf(file.name);
    const name = document.createElement('span'); name.className = 'file-name'; name.textContent = file.name;
    const size = document.createElement('span'); size.className = 'file-size'; size.textContent = formatSize(file.size);
    const remove = document.createElement('button'); remove.className = 'btn ghost tiny'; remove.textContent = '×';
    remove.onclick = () => { state.files.splice(index, 1); setFiles(state.files); };
    row.append(ext, name, size, remove);
    list.appendChild(row);
  }
  $('metric-files').textContent = state.files.length;
  renderTargets();
}

async function convert() {
  if (!state.files.length || !state.target) return;
  $('convert-btn').disabled = true;
  const snapshot = [...state.files];
  const form = new FormData();
  snapshot.forEach((file) => form.append('files', file));
  form.append('target_format', state.target);
  try {
    const result = await apiJson('/api/conversions', { method: 'POST', body: form });
    (result.task_ids || []).forEach((id, index) => {
      const file = snapshot[index];
      state.tasks.set(id, {
        id, status: 'pending', progress: 0,
        source_name: file ? file.name : id,
        source_format: file ? formatOf(file.name) : '',
        target_format: state.target,
      });
    });
    renderTasks();
    restartPolling();
  } catch (error) {
    $('target-detail').textContent = error.message;
    $('target-info').style.display = 'flex';
  } finally { $('convert-btn').disabled = false; }
}

function filteredTasks() {
  const all = [...state.tasks.values()];
  const filtered = state.filter === 'all' ? all : all.filter((task) => state.filter === 'active' ? !isTerminal(task) : task.status === state.filter);
  return filtered.sort((a, b) => (b.created_at || '').localeCompare(a.created_at || ''));
}

function renderTasks() {
  const all = [...state.tasks.values()];
  const filtered = filteredTasks();
  const pageCount = Math.max(1, Math.ceil(filtered.length / TASK_PAGE_SIZE));
  state.page = Math.min(Math.max(1, state.page), pageCount);
  const start = (state.page - 1) * TASK_PAGE_SIZE;
  const shown = filtered.slice(start, start + TASK_PAGE_SIZE);
  state.selected = new Set([...state.selected].filter((id) => state.tasks.has(id)));
  const rows = $('task-rows');
  rows.innerHTML = '';
  if (!shown.length) {
    const empty = document.createElement('div');
    empty.className = 'task-item task-empty'; empty.style.color = 'var(--muted)'; empty.textContent = '暂无任务';
    rows.appendChild(empty);
  }
  for (const task of shown) {
    const row = document.createElement('div'); row.className = 'task-item';
    const check = document.createElement('input'); check.type = 'checkbox';
    check.checked = state.selected.has(task.id);
    check.disabled = !isTerminal(task);
    check.title = isTerminal(task) ? '选中以批量下载' : '任务结束后可选中';
    check.onchange = () => { check.checked ? state.selected.add(task.id) : state.selected.delete(task.id); renderTasks(); };
    const name = document.createElement('div');
    const title = document.createElement('span'); title.className = 'task-name'; title.textContent = task.source_name || task.id;
    const sub = document.createElement('span'); sub.className = 'task-sub';
    sub.textContent = task.target_format ? `→ ${task.target_format.toUpperCase()}` : '';
    if (task.error) {
      sub.textContent += ` · ${task.error_code ? `[${task.error_code}] ` : ''}${task.error}`;
      sub.title = task.error;
    }
    const progress = document.createElement('div'); progress.className = `mini-progress ${task.status === 'completed' ? 'done' : ''}`;
    const bar = document.createElement('i'); bar.style.width = `${task.progress || 0}%`; progress.appendChild(bar);
    name.append(title, sub, progress);
    const status = document.createElement('span');
    status.className = `status ${STATUS_CLASS[task.status] || task.status}`;
    status.textContent = STATUS_TEXT[task.status] || task.status;
    const action = document.createElement('button'); action.className = 'btn tiny';
    if (task.status === 'completed') { action.textContent = '下载'; action.onclick = () => download(task.id); }
    else if (task.resumable) { action.textContent = '继续'; action.onclick = () => resume(task.id); }
    else if (isTerminal(task)) { action.textContent = '重试'; action.disabled = true; }
    else { action.textContent = '取消'; action.onclick = () => cancel(task.id); }
    const more = document.createElement('button'); more.className = 'btn ghost tiny danger'; more.textContent = '删除';
    more.title = isTerminal(task) ? '删除该任务及其结果文件' : '任务结束后可删除';
    more.disabled = !isTerminal(task);
    more.onclick = () => {
      if (more.dataset.armed === '1') { removeTask(task.id); return; }
      more.dataset.armed = '1';
      more.textContent = '确认删除';
      more.classList.remove('danger');
      more.style.color = '#d92d20';
      more.style.fontWeight = '600';
      hint('再次点击“确认删除”执行删除');
      setTimeout(() => {
        if (more.dataset.armed === '1' && more.isConnected) {
          delete more.dataset.armed;
          more.textContent = '删除';
          more.classList.add('danger');
          more.style.color = '';
          more.style.fontWeight = '';
        }
      }, 4000);
    };
    row.dataset.taskId = task.id;
    row.append(check, name, status, action, more);
    rows.appendChild(row);
  }
  $('metric-done').textContent = all.filter((t) => t.status === 'completed').length;
  $('metric-active').textContent = all.filter((t) => !isTerminal(t)).length;
  $('info-total').textContent = all.length;
  $('nav-task-count').textContent = all.filter((t) => !isTerminal(t)).length;
  $('pager-info').textContent = filtered.length ? `${filtered.length} 条任务 · 共 ${all.length} 条` : '暂无任务';
  $('pager-controls').style.display = filtered.length ? 'flex' : 'none';
  $('page-info').textContent = `${state.page} / ${pageCount}`;
  $('page-prev').disabled = state.page <= 1;
  $('page-next').disabled = state.page >= pageCount;
  const completed = all.filter((t) => t.status === 'completed').length;
  const selectedCompleted = [...state.selected].filter((id) => state.tasks.get(id)?.status === 'completed');
  $('batch-download').disabled = completed === 0;
  $('batch-download').textContent = selectedCompleted.length ? `打包下载选中 (${selectedCompleted.length})` : '打包下载';
}

/* 单链轮询：generation 防重入，失败指数退避，连续失败超限停止并提示。 */
function clearPolling() {
  if (state.timer) clearTimeout(state.timer);
  state.timer = null;
  state.generation += 1;
}
function restartPolling() {
  clearPolling();
  state.pollFailures = 0;
  poll();
}
function poll() {
  const ids = [...state.tasks.entries()].filter(([, task]) => !isTerminal(task)).map(([id]) => id);
  if (!ids.length) return;
  const generation = state.generation;
  apiFetch(`/api/tasks?ids=${encodeURIComponent(ids.join(','))}`).then(async (response) => {
    if (!response.ok) throw new Error(`查询失败 (${response.status})`);
    const tasks = await response.json();
    if (generation !== state.generation) return;
    state.pollFailures = 0;
    ids.filter((id) => !tasks.some((task) => task.id === id)).forEach((id) => {
      state.tasks.set(id, {
        ...(state.tasks.get(id) || {}), id, status: 'failed',
        error: '任务记录已被清理，请重新提交', error_code: 'task_purged',
      });
    });
    tasks.forEach((task) => state.tasks.set(task.id, task));
    renderTasks();
    if ([...state.tasks.values()].some((task) => !isTerminal(task))) {
      state.timer = setTimeout(poll, 900);
    }
  }).catch(() => {
    if (generation !== state.generation) return;
    state.pollFailures += 1;
    if (state.pollFailures >= MAX_POLL_FAILURES) {
      $('s-service').textContent = '进度查询连续失败，请重启程序';
      return;
    }
    state.timer = setTimeout(poll, Math.min(900 * (2 ** state.pollFailures), MAX_POLL_DELAY));
  });
}

/* 桌面壳（pywebview）暴露的原生保存能力；浏览器访问 /desktop 时为 null。 */
function bridgeApi() {
  return window.pywebview && window.pywebview.api ? window.pywebview.api : null;
}
function hint(text) { $('s-service').textContent = text; }

async function download(id) {
  const task = state.tasks.get(id) || { id };
  const api = bridgeApi();
  if (api) {
    const name = task.result_name || `${(task.source_name || id).replace(/\.[^.]+$/, '')}.bin`;
    try {
      const result = await api.save_task(id, name);
      if (result.ok) hint(`已保存：${result.path}`);
      else if (!result.cancelled) hint(`保存失败：${result.error || '未知错误'}`);
    } catch (error) { hint(`保存失败：${error.message || error}`); }
    return;
  }
  // 浏览器：直链附件下载
  const link = document.createElement('a');
  link.href = `/api/tasks/${id}/result`;
  link.download = '';
  document.body.appendChild(link);
  link.click();
  link.remove();
}
async function removeTask(id) {
  try {
    const response = await apiFetch(`/api/tasks/${id}`, { method: 'DELETE' });
    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      throw new Error(payload.detail || '删除失败');
    }
    state.tasks.delete(id);
    state.selected.delete(id);
    renderTasks();
    hint('已删除');
  } catch (error) { hint(error.message); }
}
async function cancel(id) {
  try {
    const response = await apiFetch(`/api/tasks/${id}/cancel`, { method: 'POST' });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(payload.detail || '取消失败');
    state.tasks.set(id, { ...(state.tasks.get(id) || {}), ...payload });
    renderTasks();
    restartPolling();
  } catch (error) { $('s-service').textContent = error.message; }
}
async function resume(id) {
  try {
    const payload = await apiJson(`/api/tasks/${id}/resume`, { method: 'POST' });
    state.tasks.set(id, payload);
    renderTasks();
    restartPolling();
  } catch (error) { $('s-service').textContent = error.message; }
}

async function downloadAll() {
  const selected = [...state.selected].filter((id) => state.tasks.get(id)?.status === 'completed');
  const ids = selected.length
    ? selected
    : [...state.tasks.values()].filter((t) => t.status === 'completed').map((t) => t.id);
  if (!ids.length) { hint('没有可打包的已完成任务'); return; }
  const api = bridgeApi();
  if (api) {
    try {
      const result = await api.save_archive(ids, 'results.zip');
      if (result.ok) hint(`已保存：${result.path}`);
      else if (!result.cancelled) hint(`打包失败：${result.error || '未知错误'}`);
    } catch (error) { hint(`打包失败：${error.message || error}`); }
    return;
  }
  try {
    const response = await apiFetch('/api/tasks/archive', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ task_ids: ids }) });
    if (!response.ok) { hint(`打包失败 (${response.status})`); return; }
    saveBlob(await response.blob(), 'results.zip');
    hint(`已打包 ${ids.length} 个结果`);
  } catch { hint('打包失败：无法连接本地服务'); }
}

function renderOps() {
  const select = $('ops-select'); select.innerHTML = '';
  const available = state.ops.filter((op) => op.available);
  if (!available.length) select.appendChild(new Option('暂无可用操作', ''));
  const order = ['页面与版面', '压缩与归档', '安全与表单', '比较与分析', '数据抽取', '其他'];
  const grouped = new Map();
  for (const op of available) {
    const name = op.category || '其他';
    if (!grouped.has(name)) grouped.set(name, []);
    grouped.get(name).push(op);
  }
  const names = [...order.filter((name) => grouped.has(name)),
    ...[...grouped.keys()].filter((name) => !order.includes(name))];
  for (const name of names) {
    const group = document.createElement('optgroup');
    group.label = name;
    for (const op of grouped.get(name)) {
      const upper = op.max_files === null ? '∞' : op.max_files;
      group.appendChild(new Option(`${op.label}（${op.min_files}–${upper}）`, op.identifier));
    }
    select.appendChild(group);
  }
  renderOpsParams();
}
function updateOpsHint() {
  const op = state.ops.find((item) => item.identifier === $('ops-select').value);
  if (!op) { $('ops-hint').textContent = '—'; return; }
  const upper = op.max_files === null ? '∞' : op.max_files;
  $('ops-hint').textContent = `${op.label}：需要 ${op.min_files}–${upper} 个文件，当前 ${state.opFiles.length} 个`;
}
function renderOpsParams() {
  updateOpsHint();
  const box = $('ops-params'); box.innerHTML = '';
  const fields = OPERATION_FIELDS[$('ops-select').value] || [];
  if (!fields.length) {
    const hint = document.createElement('span');
    hint.textContent = $('ops-select').value ? '该操作无需额外参数' : '';
    hint.style.cssText = 'font-size:11.5px;color:var(--muted)';
    box.appendChild(hint);
    return;
  }
  for (const field of fields) {
    const label = document.createElement('label'); label.textContent = `${field.label} `; label.style.fontSize = '11.5px'; label.style.color = 'var(--muted)';
    let input;
    if (field.type === 'select') { input = document.createElement('select'); for (const [v, t] of field.options) input.appendChild(new Option(t, v)); input.value = field.default; }
    else {
      input = document.createElement('input');
      input.type = field.type || 'text';
      input.value = field.default ?? '';
      if (field.min !== undefined) input.min = field.min;
      if (field.max !== undefined) input.max = field.max;
    }
    input.dataset.key = field.key;
    input.style.cssText = 'padding:5px 8px;border:1px solid var(--border-strong);border-radius:5px;font:inherit;font-size:11.5px';
    label.appendChild(input); box.appendChild(label);
  }
}
async function runOps() {
  const operation = $('ops-select').value;
  if (!operation || !state.opFiles.length) return;
  $('ops-run').disabled = true;
  const form = new FormData();
  state.opFiles.forEach((file) => form.append('files', file));
  form.append('operation', operation);
  document.querySelectorAll('#ops-params [data-key]').forEach((input) => form.append(input.dataset.key, input.value));
  try {
    const response = await apiFetch('/api/operations', { method: 'POST', body: form });
    if (!response.ok) { const payload = await response.json().catch(() => ({})); throw new Error(payload.detail?.message || payload.detail || '执行失败'); }
    const op = state.ops.find((o) => o.identifier === operation);
    saveBlob(await response.blob(), filenameOf(response, op?.result_name || 'result.bin'));
    $('ops-hint').textContent = '已完成，文件已开始下载';
  } catch (error) { $('ops-hint').textContent = error instanceof TypeError ? '无法连接本地服务，请重启程序后重试' : error.message; }
  finally { $('ops-run').disabled = false; }
}

async function parseDocument() {
  if (!state.understandingFile) return;
  $('parse-run').disabled = true;
  $('parse-result').textContent = '解析中…';
  const form = new FormData(); form.append('files', state.understandingFile);
  try {
    const result = await apiJson('/api/understand', { method: 'POST', body: form });
    state.understanding = { ...result, source_name: state.understandingFile.name };
    const lines = [result.summary, ...(result.insights || []).slice(0, 20).map((i) => `[${i.kind}] ${i.text}`)];
    $('parse-result').textContent = lines.join('\n');
    $('parse-md').disabled = false; $('parse-docx').disabled = false;
  } catch (error) { $('parse-result').textContent = error.message; }
  finally { $('parse-run').disabled = false; }
}
function downloadMd() {
  if (!state.understanding) return;
  const lines = [`# ${state.understanding.source_name}`, '', state.understanding.summary || ''];
  for (const item of state.understanding.insights || []) lines.push(`- [${item.kind}] ${item.text}`);
  saveBlob(new Blob([lines.join('\n')], { type: 'text/markdown;charset=utf-8' }), '解析结果.md');
}
async function downloadDocx() {
  if (!state.understanding) return;
  try {
    const response = await apiFetch('/api/understand/export', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ insights: state.understanding.insights || [], review_notes: '', source_name: state.understanding.source_name }) });
    if (!response.ok) { $('parse-result').textContent = `导出失败 (${response.status})`; return; }
    saveBlob(await response.blob(), filenameOf(response, '解析结果.docx'));
  } catch { $('parse-result').textContent = '导出失败：无法连接本地服务'; }
}

function renderCaps() {
  const labels = { conversion: '格式转换', operation: '文档操作', ocr: 'OCR', understanding: '文档解析' };
  const images = new Set(['png', 'jpg', 'jpeg', 'bmp', 'tiff', 'tif', 'webp', 'gif']);
  const sourceOrder = ['图片', 'HEIC', 'PDF', 'DOCX', 'DOC', 'ODT', 'RTF', 'MD', 'TXT', 'HTML', 'XLSX', 'XLS', 'CSV', 'JSON', 'PPT', 'PPTX'];
  const targetOrder = ['PDF', 'DOCX', 'DOC', 'XLSX', 'XLS', 'PPTX', 'PPT', 'PNG', 'JPG', 'BMP', 'TIFF', 'WEBP', 'GIF', 'TXT', 'MD', 'HTML', 'CSV', 'JSON'];
  const rank = (list, value) => {
    const index = list.indexOf(value);
    return index === -1 ? list.length : index;
  };
  const all = state.capabilities;
  const available = all.filter((c) => c.available).length;
  const lines = [
    `<div style="padding:8px 0;color:var(--muted)">${all.length} 项能力 · ${available} 项可用</div>`,
    '<div style="padding:0 0 8px;color:var(--muted)">可编辑 → 展示精度高；展示 → 可编辑需人工核对。</div>',
  ];
  const chip = (cap, text) => {
    const style = cap.available
      ? 'border:1px solid var(--border);border-radius:5px;padding:3px 8px;color:var(--ink)'
      : 'border:1px dashed var(--border);border-radius:5px;padding:3px 8px;color:var(--faint);text-decoration:line-through';
    const title = cap.available ? cap.label : `${cap.label} · ${cap.reason || '不可用'}`;
    return `<span title="${escapeHtml(title)}" style="${style}">${escapeHtml(text)}</span>`;
  };
  for (const kind of ['conversion', 'operation', 'ocr', 'understanding']) {
    const items = state.capabilities.filter((c) => c.kind === kind);
    if (!items.length) continue;
    lines.push(`<div style="padding:8px 0 4px;border-top:1px solid var(--border);font-weight:600">${labels[kind]}（${items.length}）</div>`);
    if (kind === 'conversion') {
      const byFamily = new Map();
      for (const cap of items) {
        const family = images.has(cap.source) ? '图片' : (cap.source || '其他').toUpperCase();
        if (!byFamily.has(family)) byFamily.set(family, new Map());
        const targets = byFamily.get(family);
        const key = cap.target || '—';
        const previous = targets.get(key);
        if (!previous || (!previous.available && cap.available)) targets.set(key, cap);
      }
      const families = [...byFamily.keys()].sort(
        (a, b) => rank(sourceOrder, a) - rank(sourceOrder, b) || a.localeCompare(b)
      );
      for (const family of families) {
        const entries = [...byFamily.get(family).entries()].sort(
          ([a], [b]) => rank(targetOrder, a.toUpperCase()) - rank(targetOrder, b.toUpperCase())
            || a.localeCompare(b)
        );
        const chips = entries.map(([target, cap]) => chip(cap, target.toUpperCase())).join(' ');
        lines.push(`<div style="display:flex;gap:10px;padding:3px 0"><span style="width:70px;flex-shrink:0;color:var(--muted)">${escapeHtml(family)}</span><span style="display:flex;flex-wrap:wrap;gap:5px">${chips}</span></div>`);
      }
    } else {
      lines.push(`<div style="display:flex;flex-wrap:wrap;gap:5px;padding:3px 0">${items.map((cap) => chip(cap, cap.label)).join('')}</div>`);
    }
  }
  $('caps-table').innerHTML = lines.join('');
}

/* 启动时恢复服务端已有任务，重启窗口不再丢列表。 */
async function restoreTasks() {
  try {
    const tasks = await apiJson('/api/tasks');
    tasks.forEach((task) => state.tasks.set(task.id, task));
    renderTasks();
    if (tasks.some((task) => !isTerminal(task))) restartPolling();
  } catch { /* 服务尚未就绪时保持空列表，能力加载会提示连接状态 */ }
}

function init() {
  try {
    _init();
    reportDiag('init_done');
  } catch (error) {
    reportDiag(`init_failed ${error && error.stack ? error.stack : error}`);
  }
}
async function reportDiag(message) {
  for (let i = 0; i < 40; i += 1) {
    const api = window.pywebview && window.pywebview.api;
    if (api && api.diag) { try { await api.diag(message); } catch (e) { /* ignore */ } return; }
    await new Promise((r) => setTimeout(r, 250));
  }
}
function _init() {
  document.querySelectorAll('.nav-item').forEach((item) => item.addEventListener('click', () => navigate(item.dataset.view)));
  $('dropzone').addEventListener('click', () => $('file-input').click());
  $('file-input').addEventListener('change', (event) => setFiles([...event.target.files]));
  $('dropzone').addEventListener('dragover', (event) => { event.preventDefault(); $('dropzone').style.background = '#f8faff'; });
  $('dropzone').addEventListener('dragleave', () => { $('dropzone').style.background = ''; });
  $('dropzone').addEventListener('drop', (event) => { event.preventDefault(); $('dropzone').style.background = ''; setFiles([...event.dataTransfer.files]); });
  $('target-select').addEventListener('change', (event) => { state.target = event.target.value; renderTargetInfo(); });
  $('convert-btn').addEventListener('click', convert);
  document.querySelectorAll('.filter').forEach((item) => item.addEventListener('click', () => {
    state.filter = item.dataset.filter; state.page = 1;
    document.querySelectorAll('.filter').forEach((f) => f.classList.toggle('active', f === item));
    renderTasks();
  }));
  $('page-prev').addEventListener('click', () => { if (state.page > 1) { state.page -= 1; renderTasks(); } });
  $('page-next').addEventListener('click', () => { state.page += 1; renderTasks(); });
  $('batch-download').addEventListener('click', downloadAll);
  $('ops-select').addEventListener('change', renderOpsParams);
  $('ops-pick').addEventListener('click', () => $('ops-files').click());
  $('ops-files').addEventListener('change', (event) => {
    state.opFiles = [...event.target.files];
    updateOpsHint();
    $('ops-run').disabled = state.opFiles.length === 0;
  });
  $('ops-run').addEventListener('click', runOps);
  $('parse-pick').addEventListener('click', () => $('parse-input').click());
  $('parse-input').addEventListener('change', (event) => {
    state.understandingFile = event.target.files[0];
    $('parse-file').textContent = state.understandingFile ? state.understandingFile.name : '尚未选择';
    $('parse-run').disabled = !state.understandingFile;
  });
  $('parse-run').addEventListener('click', parseDocument);
  $('parse-md').addEventListener('click', downloadMd);
  $('parse-docx').addEventListener('click', downloadDocx);
  $('open-output').addEventListener('click', async () => {
    try {
      const response = await apiFetch('/api/health');
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      $('s-service').textContent = `服务正常 · ${location.host}`;
    } catch { $('s-service').textContent = '服务未连接'; }
  });
  $('open-dir').addEventListener('click', async () => {
    const api = bridgeApi();
    if (!api) { hint('仅桌面版可直接打开输出目录'); return; }
    try {
      const result = await api.open_output_dir();
      hint(result.ok ? `输出目录：${result.path}` : `打开失败：${result.error}`);
    } catch (error) { hint(`打开失败：${error.message || error}`); }
  });
  loadCapabilities().then(() => { renderTasks(); renderCaps(); });
  restoreTasks();
}

// html= 内联加载时脚本运行在 DOM 已就绪之后，DOMContentLoaded 不会再触发
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init);
} else {
  init();
}

/* 桌面版启动自检：file:// 下脚本若被 WebView2 拦截或 bridge 未就绪，页面会静默空白。
   这里把各阶段状态经 bridge 落盘，便于在 storage/startup-diag.log 里定位。 */
(async () => {
  const started = Date.now();
  for (let i = 0; i < 20; i += 1) {
    const api = window.pywebview && window.pywebview.api;
    if (api && api.diag) {
      try {
        await api.diag(`bridge_ready after=${Date.now() - started}ms location=${location.href} dom=${document.readyState}`);
      } catch (e) { /* ignore */ }
      return;
    }
    await new Promise((r) => setTimeout(r, 250));
  }
})();