/* ==========================================================================
   5. 任务列表与轮询
   ========================================================================== */

/* 文档操作任务的展示名：能力表里查操作中文名，查不到时由共享内核退回操作标识。 */
function withOperationLabel(task) {
  if (!task || !task.operation || task.operation_label) return task;
  const item = state.operations.find((entry) => entry.operation === task.operation);
  return item ? { ...task, operation_label: item.label } : task;
}

/* 文档操作任务与格式转换任务共用后端任务表，但按当前页签分开显示，避免互相串台。 */
function isOperationTask(task) {
  return coreTaskScope(task) === 'ops';
}

function activeTaskScope() {
  return state.activeTab === 'ops' ? 'ops' : 'convert';
}

function scopedTasksMap() {
  const scoped = new Map();
  for (const task of coreTasksForScope(state.tasks.values(), activeTaskScope())) {
    scoped.set(task.id, task);
  }
  return scoped;
}

function filteredTasks() {
  // 最新任务排最前：新提交的任务只有乐观条目，靠 created_at 与历史任务统一排序。
  return coreFilteredTasks(scopedTasksMap(), state.taskFilter, { sortByCreated: true });
}

function renderTasks() {
  const allTasks = [...state.tasks.values()];
  const scoped = scopedTasksMap();
  const scopedList = [...scoped.values()];
  const tasks = filteredTasks();
  const { pageCount, page, shown: visible } = paginate(tasks, state.taskPage);
  state.taskPage = page;
  if (taskTitle) {
    taskTitle.textContent = activeTaskScope() === 'ops' ? '文档操作任务' : '转换任务';
  }
  taskCount.textContent = scoped.size ? `(${scoped.size})` : '';
  const runningConvert = allTasks.filter((task) => !isOperationTask(task) && !isTerminal(task)).length;
  const runningOperations = allTasks.filter((task) => isOperationTask(task) && !isTerminal(task)).length;
  if (tabTaskCount) {
    tabTaskCount.textContent = runningConvert ? String(runningConvert) : '';
    tabTaskCount.hidden = runningConvert === 0;
  }
  if (tabOpTaskCount) {
    tabOpTaskCount.textContent = runningOperations ? String(runningOperations) : '';
    tabOpTaskCount.hidden = runningOperations === 0;
  }
  clearCompleted.disabled = !scopedList.some((task) => task.status === 'completed');
  downloadAll.disabled = !scopedList.some((task) => task.status === 'completed');

  const countMap = {
    all: scopedList.length,
    active: scopedList.filter((task) => !isTerminal(task)).length,
    completed: scopedList.filter((task) => task.status === 'completed').length,
    failed: scopedList.filter((task) => task.status === 'failed' || task.status === 'expired').length,
  };
  taskFilter.querySelectorAll('.filter-btn').forEach((button) => {
    button.classList.toggle('active', button.dataset.filter === state.taskFilter);
    const badge = button.querySelector('.filter-count');
    if (badge) badge.textContent = String(countMap[button.dataset.filter] ?? 0);
  });

  const selected = [...state.selected].filter((id) => scoped.has(id));
  state.selected = new Set(selected);
  selectedCount.textContent = `已选 ${selected.length} 项`;
  batchBar.hidden = selected.length === 0;
  batchDownload.disabled = !selected.some((id) => state.tasks.get(id).status === 'completed');
  const selectable = visible.filter((task) => isTerminal(task));
  selectAll.checked = selectable.length > 0 && selectable.every((task) => state.selected.has(task.id));
  selectAll.indeterminate = !selectAll.checked && selectable.some((task) => state.selected.has(task.id));

  taskList.innerHTML = '';
  if (!tasks.length) {
    taskList.appendChild(el('div', 'empty-state', '没有符合条件的任务'));
  }
  taskPager.hidden = pageCount <= 1;
  const limitHint = state.taskTotal > allTasks.length
    ? ` · 仅显示最近加载的 ${allTasks.length} 条（共 ${state.taskTotal} 条）`
    : '';
  pageInfo.textContent = `第 ${state.taskPage} / ${pageCount} 页 · 共 ${tasks.length} 条${limitHint}`;
  pagePrev.disabled = state.taskPage <= 1;
  pageNext.disabled = state.taskPage >= pageCount;

  for (const [index, task] of visible.entries()) {
    const view = coreTaskViewModel(task, (state.taskPage - 1) * TASK_PAGE_SIZE + index + 1);
    const row = el('div', 'task');
    row.dataset.taskId = view.id;
    row.dataset.status = view.status;

    // 列 1：勾选（只有终态任务可批量操作）
    const checkCell = el('div');
    if (view.selectable) {
      const check = el('input', 'task-check');
      check.type = 'checkbox';
      check.checked = state.selected.has(view.id);
      check.title = '选中以批量操作';
      check.setAttribute('aria-label', `选择 ${view.name}`);
      check.onchange = () => {
        if (check.checked) state.selected.add(view.id);
        else state.selected.delete(view.id);
        renderTasks();
      };
      checkCell.appendChild(check);
    }
    row.appendChild(checkCell);

    // 列 2：序号（按当前筛选连续编号，翻页延续）
    row.appendChild(el('div', 'task-index', view.number));

    // 列 3：文件名 + 转换方向 + 提交时间
    const file = el('div', 'task-file');
    const name = el('div', 'task-name', view.name);
    name.title = view.name;
    const sub = el('div', 'task-sub', view.detail);
    sub.title = view.timeFull;
    file.append(name, sub);
    row.appendChild(file);

    // 列 4：状态
    const statusCell = el('div');
    statusCell.appendChild(el('span', `badge ${view.status}`, view.statusText));
    row.appendChild(statusCell);

    // 列 5：进度条 + 百分比
    const progressCell = el('div', 'task-progress');
    const progress = el('div', `progress ${view.progressState}`);
    const bar = el('i');
    bar.style.width = `${view.progress}%`;
    progress.appendChild(bar);
    progressCell.append(progress, el('span', 'pct', view.progressText));
    row.appendChild(progressCell);

    // 列 6：产物形态 / 自动回退提示 / 阶段与错误
    const notes = el('div', 'task-notes');
    if (view.artifactText) {
      const formLine = el('div', 'artifact-line');
      formLine.appendChild(el('span', `artifact-tag ${view.artifactKind}`, view.artifactText));
      formLine.appendChild(el('span', 'artifact-meta', view.artifactMeta));
      notes.appendChild(formLine);
      if (view.artifactHint) {
        notes.appendChild(el('div', 'artifact-hint', view.artifactHint));
      }
    }
    if (!view.artifactText || view.notes !== '—') {
      notes.appendChild(el('div', `note-line${view.hasError ? ' failed' : ''}`, view.notes));
    }
    notes.title = [view.artifactMeta, view.artifactHint, view.notes !== '—' ? view.notes : '']
      .filter(Boolean)
      .join('\n');
    row.appendChild(notes);

    // 列 7：操作
    const action = el('div', 'task-actions');
    if (view.status === 'completed') {
      const button = el('button', 'btn btn-ghost btn-small', '下载');
      button.onclick = async () => {
        try {
          const response = await apiFetch(`/api/tasks/${view.id}/result`);
          if (!response.ok) {
            throw new Error(errorMessage(await response.json().catch(() => ({})), '下载失败'));
          }
          const disposition = response.headers.get('content-disposition') || '';
          const headerName = dispositionFilename(disposition);
          const ext = task.target_format ? `.${String(task.target_format).toLowerCase()}` : '';
          const resultName = headerName || view.resultName || `result_${view.id}${ext}`;
          downloadBlob(await response.blob(), resultName);
        } catch (error) {
          toast(error.message, true);
        }
      };
      action.appendChild(button);
    }
    if (view.cancelable) {
      const cancel = el('button', 'btn btn-ghost btn-small', '取消');
      cancel.title = '请求取消该任务';
      cancel.onclick = () => cancelTask(view.id);
      action.appendChild(cancel);
    }
    if (view.resumable) {
      const resume = el('button', 'btn btn-ghost btn-small', '继续');
      resume.title = '从失败处重新执行该任务';
      resume.onclick = () => resumeTask(view.id);
      action.appendChild(resume);
    }
    const remove = el('button', 'task-remove', '×');
    remove.title = view.deletable ? '删除任务并回收文件' : '请先取消任务再删除';
    remove.disabled = !view.deletable;
    remove.setAttribute('aria-label', `删除 ${view.name}`);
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
    state.tasks.set(id, withOperationLabel(payload));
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
  const ids = [...scopedTasksMap().values()]
    .filter((task) => task.status === 'completed')
    .map((task) => task.id);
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
    tasks.forEach((task) => state.tasks.set(task.id, withOperationLabel(task)));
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

async function downloadArchive(onlyIds = null) {
  const ids = onlyIds || [...scopedTasksMap().values()]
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
