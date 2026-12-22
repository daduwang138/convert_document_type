/* 页面入口：页签、全局事件绑定与初始化；状态/工具见 app-core.js，各工作区见 app-*.js。 */
/* ==========================================================================
   8. 页签、事件与初始化
   ========================================================================== */

function activateTab(name) {
  const target = [...document.querySelectorAll('.tab-btn')].find((item) => item.dataset.tab === name);
  if (!target) return false;
  const nextTab = target.dataset.tab;
  const changed = state.activeTab !== nextTab;
  state.activeTab = nextTab;
  document.body.dataset.tab = nextTab;
  document.querySelectorAll('.tab-btn').forEach((item) => {
    const active = item === target;
    item.classList.toggle('active', active);
    item.setAttribute('aria-selected', String(active));
  });
  document.querySelectorAll('.tab-panel').forEach((panel) => {
    panel.classList.toggle('active', panel.dataset.tab === nextTab);
  });
  if (changed) state.taskPage = 1;
  if (typeof renderTasks === 'function') renderTasks();
  return true;
}

document.querySelectorAll('.tab-btn').forEach((button) => {
  button.addEventListener('click', () => activateTab(button.dataset.tab));
  button.addEventListener('keydown', (event) => {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
    event.preventDefault();
    const buttons = [...document.querySelectorAll('.tab-btn')];
    const index = buttons.indexOf(button);
    const next = buttons[(index + (event.key === 'ArrowRight' ? 1 : -1) + buttons.length) % buttons.length];
    next.focus();
    activateTab(next.dataset.tab);
  });
});

// ?tab=caps 之类的深链接：便于收藏、分享和截图核对指定页签。
activateTab(new URLSearchParams(location.search).get('tab') || 'convert');

function openFilePicker() {
  fileInput.click();
}

dropzone.addEventListener('click', openFilePicker);
dropzone.addEventListener('keydown', (event) => {
  if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault();
    openFilePicker();
  }
});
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
if (clearFilesBtn) clearFilesBtn.addEventListener('click', clearFiles);
convertBtn.addEventListener('click', startConversion);

if (imageExportField) {
  const presetSelect = $('img-preset');
  if (presetSelect) {
    presetSelect.addEventListener('change', (event) => applyImagePreset(event.target.value));
  }
  const background = $('img-background');
  if (background) {
    background.addEventListener('change', renderImageExportField);
  }
  imageExportField.querySelectorAll('.image-export-grid input, .image-export-grid select').forEach((node) => {
    if (node.id === 'img-preset' || node.id === 'img-bg-custom') return;
    node.addEventListener('input', () => {
      if (presetSelect && presetSelect.value !== 'custom') {
        presetSelect.value = 'custom';
        renderImageExportField();
      }
    });
  });
}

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
  const top = table.getBoundingClientRect().top + window.scrollY - 72;
  if (Math.abs(window.scrollY - top) < 4) return;
  window.scrollTo({ top, behavior: 'smooth' });
}

if (opSearch) {
  opSearch.addEventListener('input', () => {
    state.operationQuery = opSearch.value;
    renderOperationPicker();
  });
}
operationPick.addEventListener('click', () => operationInput.click());
operationInput.addEventListener('change', () => {
  setOperationFiles([...operationInput.files]);
  operationInput.value = '';
});
if (operationDropzone) {
  ['dragenter', 'dragover'].forEach((event) =>
    operationDropzone.addEventListener(event, (e) => {
      e.preventDefault();
      operationDropzone.classList.add('dragover');
    })
  );
  ['dragleave', 'drop'].forEach((event) =>
    operationDropzone.addEventListener(event, (e) => {
      e.preventDefault();
      operationDropzone.classList.remove('dragover');
    })
  );
  operationDropzone.addEventListener('drop', (e) => setOperationFiles([...e.dataTransfer.files]));
  operationDropzone.addEventListener('click', (e) => {
    if (!e.target.closest('button')) operationInput.click();
  });
}
operationSelect.addEventListener('change', () => {
  renderOperationPicker();
  updateOperationHint();
});
operationRun.addEventListener('click', runOperation);

capSearch.addEventListener('input', renderMatrix);
capOnlyAvailable.addEventListener('change', renderMatrix);
if (capKindFilter) {
  capKindFilter.addEventListener('click', (event) => {
    const button = event.target.closest('.cap-kind-btn');
    if (!button) return;
    state.capKind = button.dataset.capKind;
    capKindFilter.querySelectorAll('.cap-kind-btn').forEach((item) => {
      const active = item === button;
      item.classList.toggle('active', active);
      item.setAttribute('aria-selected', String(active));
    });
    renderMatrix();
  });
}

// 深浅色主题：head 内联脚本已在首屏前按本地偏好/系统偏好设置 data-theme，
// 这里同步按钮状态、处理手动切换并监听系统配色变化（未手动选择时跟随）。
function currentTheme() {
  return document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light';
}

function applyTheme(theme, persist) {
  const dark = theme === 'dark';
  document.documentElement.dataset.theme = dark ? 'dark' : 'light';
  const toggle = document.getElementById('theme-toggle');
  if (toggle) {
    const label = dark ? '切换到浅色主题' : '切换到深色主题';
    toggle.setAttribute('aria-pressed', String(dark));
    toggle.setAttribute('aria-label', label);
    toggle.title = label;
  }
  if (persist) {
    try {
      localStorage.setItem('convert_theme', dark ? 'dark' : 'light');
    } catch (error) {
      /* 隐私模式下 localStorage 可能不可用，忽略即可 */
    }
  }
}

function initTheme() {
  const toggle = document.getElementById('theme-toggle');
  if (!toggle) return;
  let initial = document.documentElement.dataset.theme;
  if (initial !== 'dark' && initial !== 'light') {
    let saved = null;
    try {
      saved = localStorage.getItem('convert_theme');
    } catch (error) {
      saved = null;
    }
    if (saved === 'dark' || saved === 'light') initial = saved;
    else if (window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches) initial = 'dark';
    else initial = 'light';
  }
  applyTheme(initial, false);
  toggle.addEventListener('click', () => {
    applyTheme(currentTheme() === 'dark' ? 'light' : 'dark', true);
  });
  if (window.matchMedia) {
    const media = window.matchMedia('(prefers-color-scheme: dark)');
    const onChange = (event) => {
      let saved = null;
      try {
        saved = localStorage.getItem('convert_theme');
      } catch (error) {
        saved = null;
      }
      if (!saved) applyTheme(event.matches ? 'dark' : 'light', false);
    };
    if (media.addEventListener) media.addEventListener('change', onChange);
  }
}

initTheme();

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
