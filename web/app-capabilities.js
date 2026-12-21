/* ==========================================================================
   7. 能力中心
   ========================================================================== */

function capChip(item, text, { clickable = false } = {}) {
  const chip = el('span', 'cap-chip', text);
  chip.dataset.quality = item.quality || '';
  chip.dataset.available = String(item.available);
  chip.title = item.available
    ? `${item.label} · ${QUALITY[item.quality] || item.quality || ''}`
    : `${item.label} · ${item.reason || '不可用'}`;
  if (clickable) {
    chip.classList.add('clickable');
    chip.setAttribute('role', 'button');
    chip.tabIndex = 0;
    chip.title += ' · 点击转到文档操作';
    const open = () => openOperationFromCapability(item.identifier);
    chip.addEventListener('click', open);
    chip.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        open();
      }
    });
  }
  return chip;
}

function renderSummary() {
  const all = state.transformations;
  const available = all.filter((item) => item.available).length;
  const missing = all.length - available;
  capSummary.innerHTML = `<span class="cap-stat"><span>能力总数</span><b>${all.length}</b> 项能力</span>`
    + `<span class="cap-stat ok"><span>当前可用</span><b>${available}</b> 项可用</span>`
    + (missing
      ? `<span class="cap-stat warn"><span>需要依赖</span><b>${missing}</b> 项需额外依赖</span>`
      : '');
}

function renderMatrix() {
  const query = (capSearch.value || '').trim().toLowerCase();
  const onlyAvailable = capOnlyAvailable.checked;
  const kindFilter = state.capKind;
  matrixBody.innerHTML = '';
  let shown = 0;

  for (const kind of ['conversion', 'operation', 'ocr']) {
    if (kindFilter !== 'all' && kindFilter !== kind) continue;
    const items = state.transformations.filter((item) => item.kind === kind);
    const matched = items.filter((item) =>
      (!onlyAvailable || item.available)
      && (!query
        || `${item.label} ${item.source || ''} ${item.target || ''} ${item.identifier || ''} ${item.category || ''}`
          .toLowerCase().includes(query))
    );
    if (!matched.length) continue;
    shown += matched.length;
    const heading = el('div', 'cap-kind', `${KIND_LABEL[kind] || kind}（${matched.length}）`);
    matrixBody.appendChild(heading);

    if (kind === 'conversion') {
      const grid = el('div', 'cap-grid');
      for (const { family, targets: entries } of groupConversions(matched)) {
        const row = el('div', 'cap-group');
        row.appendChild(el('div', 'cap-source', family));
        const targets = el('div', 'cap-targets');
        for (const { target, item } of entries) {
          targets.appendChild(capChip(item, target === '—' ? '—' : target.toUpperCase()));
        }
        row.appendChild(targets);
        grid.appendChild(row);
      }
      matrixBody.appendChild(grid);
    } else if (kind === 'operation') {
      const grid = el('div', 'cap-grid');
      const byCategory = new Map();
      for (const item of matched) {
        const category = item.category || '其他';
        if (!byCategory.has(category)) byCategory.set(category, []);
        byCategory.get(category).push(item);
      }
      const ordered = [
        ...OP_CATEGORY_ORDER.filter((name) => byCategory.has(name)),
        ...[...byCategory.keys()].filter((name) => !OP_CATEGORY_ORDER.includes(name)),
      ];
      for (const category of ordered) {
        const row = el('div', 'cap-group');
        row.appendChild(el('div', 'cap-source', category));
        const targets = el('div', 'cap-targets');
        for (const item of byCategory.get(category)) {
          targets.appendChild(capChip(item, item.label, { clickable: true }));
        }
        row.appendChild(targets);
        grid.appendChild(row);
      }
      matrixBody.appendChild(grid);
    } else {
      const grid = el('div', 'cap-grid');
      const row = el('div', 'cap-group solo');
      const targets = el('div', 'cap-targets');
      for (const item of matched) targets.appendChild(capChip(item, item.label));
      row.appendChild(targets);
      grid.appendChild(row);
      matrixBody.appendChild(grid);
    }
  }

  if (capResultCount) {
    capResultCount.textContent = `显示 ${shown} / ${state.transformations.length} 项`;
  }
  if (!shown) {
    const empty = el('div', 'cap-empty', onlyAvailable ? '当前没有可用能力' : '没有匹配的能力');
    matrixBody.appendChild(empty);
  }
}

function renderOcrStatus() {
  const item = state.ocrCapability;
  if (!item) {
    ocrStatusNode.textContent = 'OCR 能力信息不可用，请刷新页面重试';
    ocrStatusNode.className = 'hint error ocr-status';
    return;
  }
  ocrStatusNode.textContent = item.available
    ? `OCR 引擎可用：${item.label}`
    : `OCR 暂不可用：${item.reason || '缺少运行时'}`;
  ocrStatusNode.className = item.available ? 'hint ocr-status' : 'hint error ocr-status';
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
        hint: item.hint,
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
    tasks.forEach((task) => state.tasks.set(task.id, withOperationLabel(task)));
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
    // 能力表可能晚于首屏任务到达：补上已有操作任务的中文名后重排任务列表。
    let relabeled = false;
    state.tasks.forEach((task, id) => {
      const next = withOperationLabel(task);
      if (next !== task) {
        state.tasks.set(id, next);
        relabeled = true;
      }
    });
    if (relabeled) renderTasks();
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
