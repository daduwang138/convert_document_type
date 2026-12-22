/* ==========================================================================
   6. 文档操作工作区
   ========================================================================== */

function operationRange(item) {
  if (item.max_files === item.min_files) return `${item.min_files} 个文件`;
  if (item.max_files === null || item.max_files === undefined) return `至少 ${item.min_files} 个文件`;
  return `${item.min_files}–${item.max_files} 个文件`;
}

function renderOperations() {
  operationSelect.innerHTML = '';
  if (!state.operations.length) {
    operationSelect.appendChild(new Option('操作列表加载失败', ''));
    operationSelect.disabled = true;
    renderOperationCategories();
    renderOperationPicker();
    updateOperationHint();
    return;
  }

  const groups = new Map();
  for (const item of state.operations) {
    const key = item.category || '其他';
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(item);
  }
  const names = [
    ...OP_CATEGORY_ORDER.filter((name) => groups.has(name)),
    ...[...groups.keys()].filter((name) => !OP_CATEGORY_ORDER.includes(name)),
  ];
  for (const name of names) {
    const group = document.createElement('optgroup');
    group.label = name;
    for (const item of groups.get(name)) {
      const option = new Option(`${item.label}（${operationRange(item)}）`, item.operation);
      option.disabled = !item.available;
      group.appendChild(option);
    }
    operationSelect.appendChild(group);
  }
  const first = [...operationSelect.options].find((option) => !option.disabled && option.value);
  if (first) operationSelect.value = first.value;
  operationSelect.disabled = !first;
  renderOperationCategories();
  renderOperationPicker();
  updateOperationHint();
}

function renderOperationCategories() {
  if (!opCategories) return;
  opCategories.innerHTML = '';
  if (!state.operations.length) return;
  const counts = new Map();
  for (const item of state.operations) {
    const category = item.category || '其他';
    counts.set(category, (counts.get(category) || 0) + 1);
  }
  const categories = [
    ...OP_CATEGORY_ORDER.filter((name) => counts.has(name)),
    ...[...counts.keys()].filter((name) => !OP_CATEGORY_ORDER.includes(name)),
  ];
  const items = [{ id: 'all', label: '全部', count: state.operations.length }]
    .concat(categories.map((name) => ({ id: name, label: name, count: counts.get(name) })));
  for (const item of items) {
    const button = el('button', 'op-cat-btn');
    button.type = 'button';
    button.dataset.category = item.id;
    button.setAttribute('role', 'tab');
    button.setAttribute('aria-selected', String(state.operationCategory === item.id));
    button.classList.toggle('active', state.operationCategory === item.id);
    button.append(document.createTextNode(item.label), el('span', 'op-cat-count', String(item.count)));
    button.onclick = () => {
      state.operationCategory = item.id;
      const visible = filteredOperations();
      if (visible.length && !visible.some((op) => op.operation === operationSelect.value)) {
        const firstAvailable = visible.find((op) => op.available) || visible[0];
        operationSelect.value = firstAvailable.operation;
        updateOperationHint();
      }
      renderOperationCategories();
      renderOperationPicker();
    };
    opCategories.appendChild(button);
  }
}

function filteredOperations() {
  const query = state.operationQuery.trim().toLowerCase();
  return state.operations.filter((item) => {
    const categoryOk = state.operationCategory === 'all' || item.category === state.operationCategory;
    const queryOk = !query
      || `${item.label} ${item.operation} ${item.category || ''} ${item.result_name || ''}`
        .toLowerCase().includes(query);
    return categoryOk && queryOk;
  });
}

function renderOperationPicker() {
  if (!opList) return;
  opList.innerHTML = '';
  const items = filteredOperations();
  if (!items.length) {
    opList.appendChild(el('div', 'op-empty', '没有匹配的操作'));
    return;
  }
  for (const item of items) {
    const card = el('button', 'op-card');
    card.type = 'button';
    card.dataset.operation = item.operation;
    card.classList.toggle('active', operationSelect.value === item.operation);
    card.classList.toggle('unavailable', !item.available);
    card.setAttribute('aria-pressed', String(operationSelect.value === item.operation));

    const icon = el('span', 'op-card-ico');
    icon.innerHTML = CATEGORY_ICONS[item.category] || CATEGORY_ICONS['其他'];
    const body = el('span', 'op-card-body');
    body.appendChild(el('strong', '', item.label));
    body.appendChild(el('small', '', `${item.category || '其他'} · ${operationRange(item)}${item.available ? '' : ' · 需依赖'}`));
    card.append(icon, body);
    card.title = item.label;
    card.onclick = () => selectOperation(item.operation);
    opList.appendChild(card);
  }
}

function selectOperation(identifier) {
  if (!identifier) return;
  operationSelect.value = identifier;
  renderOperationPicker();
  updateOperationHint();
}

function renderOperationDetail(item) {
  if (!opTitle) return;
  if (!item) {
    opTitle.textContent = state.operations.length ? '选择一个文档操作' : '操作列表暂不可用';
    opDesc.textContent = state.operations.length
      ? '从左侧列表选择操作，添加文件并填写必要参数后即可执行，执行进度与结果下载在下方任务列表中查看。'
      : '请刷新页面重试，或检查本地服务状态。';
    [opCategoryBadge, opAvailability, opRequirement, opResult].forEach((node) => {
      if (node) node.hidden = true;
    });
    return;
  }
  opTitle.textContent = item.label;
  opDesc.textContent = OPERATION_BLURB[item.operation] || '执行后直接下载结果，可先在上方查看文件数量要求。';
  if (opCategoryBadge) {
    opCategoryBadge.textContent = item.category || '其他';
    opCategoryBadge.hidden = false;
  }
  if (opAvailability) {
    opAvailability.textContent = item.available ? '可用' : (item.reason || '当前不可用');
    opAvailability.className = `op-pill ${item.available ? 'ok' : 'warn'}`;
    opAvailability.hidden = false;
  }
  if (opRequirement) {
    opRequirement.textContent = operationRange(item);
    opRequirement.hidden = false;
  }
  if (opResult) {
    opResult.textContent = item.result_name ? `输出 ${item.result_name}` : '';
    opResult.hidden = !item.result_name;
  }
}

function renderOperationFiles() {
  const count = state.operationFiles.length;
  if (operationFilesLabel) {
    operationFilesLabel.textContent = count ? `已选择 ${count} 个文件` : '尚未选择文件，支持拖拽到此处';
  }
  if (!operationFileList) return;
  operationFileList.innerHTML = '';
  state.operationFiles.forEach((file, index) => {
    const chip = el('span', 'op-file-chip');
    chip.appendChild(el('span', 'op-file-chip-name', file.name));
    const remove = el('button', 'op-file-remove', '×');
    remove.type = 'button';
    remove.title = '移除';
    remove.setAttribute('aria-label', `移除 ${file.name}`);
    remove.onclick = () => {
      state.operationFiles.splice(index, 1);
      renderOperationFiles();
      updateOperationHint();
    };
    chip.appendChild(remove);
    operationFileList.appendChild(chip);
  });
}

function setOperationFiles(incoming) {
  state.operationFiles = [...incoming];
  renderOperationFiles();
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
      operationParams.appendChild(el('span', 'hint', '该操作无需额外参数，直接执行即可'));
    }
    return;
  }
  for (const field of fields) {
    const label = el('label', 'param-field');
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
  renderOperationDetail(item);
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
  const range = item.max_files === item.min_files
    ? `${item.min_files}`
    : (item.max_files ? `${item.min_files}–${item.max_files}` : `至少 ${item.min_files}`);
  const valid = count >= item.min_files
    && (item.max_files === null || count <= item.max_files);
  operationHint.textContent = valid
    ? `文件数量符合要求（当前 ${count} 个），可以执行`
    : `需要 ${range} 个文件，当前 ${count} 个`;
  operationHint.className = valid ? 'hint' : 'hint';
  operationRun.disabled = !valid;
}

async function runOperation() {
  const operation = operationSelect.value;
  if (!operation || !state.operationFiles.length) return;

  const snapshot = [...state.operationFiles];
  const item = state.operations.find((entry) => entry.operation === operation);
  const form = new FormData();
  snapshot.forEach((file) => form.append('files', file));
  form.append('operation', operation);
  operationParams.querySelectorAll('input, select').forEach((input) => {
    form.append(input.dataset.key, input.value);
  });
  const buttonLabel = operationRun.querySelector('span');
  const previousLabel = buttonLabel ? buttonLabel.textContent : '开始处理';
  operationRun.disabled = true;
  if (buttonLabel) buttonLabel.textContent = '正在提交…';

  try {
    const response = await apiFetch('/api/operations', { method: 'POST', body: form });
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(errorMessage(payload, '提交失败'));
    }
    // 操作走后台任务：先乐观插入任务行，再由轮询接管进度、取消与下载。
    const taskIds = payload.task_ids || [];
    taskIds.forEach((id, index) => {
      const file = snapshot[0];
      state.tasks.set(id, {
        id,
        source_name: file ? file.name : '未命名文件',
        source_format: file ? formatOf(file.name) : '',
        target_format: item ? String(item.result_format || '').toLowerCase() : '',
        kind: 'operation',
        operation,
        operation_label: item ? item.label : '',
        status: 'pending',
        progress: 0,
        created_at: coreNowIso(index),
      });
    });
    state.taskTotal += taskIds.length;
    setHint(`已提交 ${taskIds.length} 个任务，可在下方任务列表查看进度并下载结果`);
    renderTasks();
    if (typeof revealTaskList === 'function') revealTaskList();
    state.pollFailures = 0;
    clearPolling();
    poll();
    if (buttonLabel) buttonLabel.textContent = previousLabel;
    updateOperationHint();
  } catch (error) {
    const message = error instanceof TypeError
      ? '无法连接本地服务，请确认程序仍在运行，然后刷新页面重试'
      : error.message;
    if (buttonLabel) buttonLabel.textContent = previousLabel;
    updateOperationHint();
    // 错误提示写在 updateOperationHint 之后，避免被其重置覆盖。
    operationHint.textContent = message;
    operationHint.className = 'hint error';
    toast(message, true);
  }
}

function openOperationFromCapability(identifier) {
  activateTab('ops');
  state.operationCategory = 'all';
  if (opSearch) opSearch.value = '';
  state.operationQuery = '';
  renderOperationCategories();
  operationSelect.value = identifier;
  renderOperationPicker();
  updateOperationHint();
}
