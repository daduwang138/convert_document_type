const fs = require('fs');
const path = require('path');
const vm = require('vm');

const root = path.resolve(__dirname, '..', '..');
// 与 index.html 的加载顺序一致：先共享参数定义与共享内核，再 app.js。
const sharedFields = fs.readFileSync(path.join(root, 'web', 'operation-fields.js'), 'utf8');
const sharedCore = fs.readFileSync(path.join(root, 'web', 'core.js'), 'utf8');
const source = fs.readFileSync(path.join(root, 'web', 'app.js'), 'utf8');
const NodeURLSearchParams = URLSearchParams;

const view = [
  {
    kind: 'conversion', source: 'txt', target: 'docx',
    identifier: 'txt->docx', label: '文本 → Word', quality: 'high',
    available: true, reason: '', min_files: 1, max_files: null, result_name: null,
  },
  {
    kind: 'operation', source: '', target: 'pdf',
    identifier: 'merge_pdf', label: '合并 PDF', quality: 'high',
    available: true, reason: '', min_files: 2, max_files: null, result_name: 'merged.pdf',
  },
  {
    kind: 'ocr', source: 'pdf', target: 'pdf/txt',
    identifier: 'ocr', label: '扫描件 OCR', quality: 'best_effort',
    available: false, reason: '缺少运行时', min_files: 1, max_files: 1, result_name: null,
  },
];

class El {
  constructor(tag = 'div') {
    this.tagName = tag;
    this.children = [];
    this.className = '';
    this.textContent = '';
    this.value = '';
    this.disabled = false;
    this.style = {};
    this.title = '';
    this._innerHTML = '';
    this.dataset = {};
    this.classList = { add() {}, remove() {}, toggle() {} };
  }
  appendChild(child) { this.children.push(child); return child; }
  append(...items) { this.children.push(...items); }
  addEventListener() {}
  remove() {}
  click() {}
  get innerHTML() { return this._innerHTML; }
  set innerHTML(value) { this._innerHTML = value; this.children = []; }
  get options() {
    return this.children.flatMap((child) =>
      child.tagName === 'optgroup' ? child.children : [child]
    );
  }
}

class Option {
  constructor(text, value) {
    this.textContent = text;
    this.text = text;
    this.value = value;
    this.disabled = false;
  }
}

const nodes = new Map();
function node(id) {
  if (!nodes.has(id)) {
    const element = new El();
    if (id === 'understand-export' || id === 'operation-run') element.disabled = true;
    nodes.set(id, element);
  }
  return nodes.get(id);
}

const fetchCalls = [];
const document = {
  getElementById: node,
  createElement: (tag) => new El(tag),
  querySelectorAll: () => [],
  body: new El('body'),
  addEventListener: () => {},
  hidden: false,
};

class AbortController {
  constructor() {
    this.signal = { aborted: false };
  }
  abort() {
    this.signal.aborted = true;
  }
}

const context = {
  document,
  window: { addEventListener: () => {}, location: {} },
  location: { search: '' },
  sessionStorage: {
    store: {},
    getItem(key) { return this.store[key] || null; },
    setItem(key, value) { this.store[key] = String(value); },
  },
  URLSearchParams: NodeURLSearchParams,
  Headers: class {
    constructor(init = {}) { this.values = { ...init }; }
    set(key, value) { this.values[key] = value; }
  },
  Option,
  AbortController,
  console,
  Blob: class { constructor(parts) { this.parts = parts; } },
  FormData: class {},
  URL: { createObjectURL: () => 'blob:mock', revokeObjectURL() {} },
  setTimeout: () => 0,
  clearTimeout: () => {},
  fetch: async (url) => {
    fetchCalls.push(url);
    if (url === '/api/transformations') {
      return { ok: true, json: async () => view };
    }
    return { ok: false, status: 404, json: async () => ({}) };
  },
};
context.globalThis = context;
vm.createContext(context);
vm.runInContext(
  `${sharedFields}\n${sharedCore}\n${source}\n;globalThis.__state = state; globalThis.__pollDelay = pollDelay;`
  + ` globalThis.__renderTasks = renderTasks; globalThis.__MAX = MAX_POLL_FAILURES;`
  + ` globalThis.__filteredTasks = filteredTasks;`
  + ` globalThis.__toggleSelectAll = toggleSelectAll; globalThis.__downloadArchive = downloadArchive;`
  + ` globalThis.__renderTargets = renderTargets; globalThis.__insightsToMarkdown = insightsToMarkdown;`,
  context
);

setImmediate(() => {
  const state = context.__state;
  state.understanding = {
    provider: 'heuristic', summary: '1 页，2 条', source_name: 'sample.pdf',
    insights: [
      { kind: 'title', text: 'Sample Title', page: 0 },
      { kind: 'key_value', text: 'A: B', key: 'A', value: 'B', page: 0 },
    ],
  };
  const understandingMarkdown = context.__insightsToMarkdown();
  state.understanding = null;
  state.files = [{ name: 'source.txt', size: 10 }];
  context.__renderTargets();
  const targetOptions = node('target-select').children.map((option) => option.textContent);
  const targetInfoParts = {
    source: node('ti-source').textContent,
    target: node('ti-target').textContent,
    quality: node('ti-quality').textContent,
    state: node('ti-state').textContent,
    desc: node('ti-desc').textContent,
  };
  state.files = [];
  context.__renderTargets();

  const matrixBody = node('matrix-body');
  const groupTitles = matrixBody.children
    .filter((child) => child.className === 'cap-kind')
    .map((child) => child.textContent);
  const groups = matrixBody.children.flatMap((child) =>
    child.className === 'cap-grid'
      ? child.children.filter((item) => item.className === 'cap-group')
      : (child.className.startsWith('cap-group') ? [child] : [])
  );
  const rows = groups.flatMap((group) => {
    const targets = group.children.find((child) => child.className === 'cap-targets');
    return targets ? targets.children.map((chip) => ({
      text: chip.textContent,
      quality: chip.dataset.quality,
      available: chip.dataset.available,
      title: chip.title,
    })) : [];
  });

  state.tasks.set('pending-task', {
    id: 'pending-task',
    source_name: 'a.pdf',
    source_format: 'pdf',
    target_format: 'txt',
    status: 'pending',
    progress: 0,
  });
  context.__renderTasks();
  const collectButtons = (cards) => cards.flatMap((card) => [
    ...card.children.filter((element) => element.tagName === 'button'),
    ...card.children.flatMap((section) => (section.children || []).filter(
      (element) => element.tagName === 'button'
    )),
  ]);
  const buttons = collectButtons(node('task-list').children)
    .map((element) => element.textContent);

  const filters = ['active', 'completed', 'failed'].map((name) => {
    state.taskFilter = name;
    const ids = context.__filteredTasks().map((task) => task.id);
    state.taskFilter = 'all';
    return ids;
  });
  state.tasks.set('done-task', {
    id: 'done-task', source_name: 'b.pdf', status: 'completed', progress: 100,
  });
  context.__renderTasks();
  const completedButtons = collectButtons(node('task-list').children)
    .map((element) => ({ text: element.textContent, disabled: element.disabled }));

  context.__toggleSelectAll();
  const selectedAfterAll = [...state.selected];
  const batchVisible = !node('batch-bar').hidden;
  const countText = node('selected-count').textContent;
  const downloadEnabled = !node('batch-download').disabled;
  const taskCountText = node('task-count').textContent;
  state.selected.clear();
  context.__renderTasks();

  // 分页：补足任务到 8 条，验证每页 5 条与翻页
  for (let index = 0; index < 6; index += 1) {
    state.tasks.set(`pg-${index}`, {
      id: `pg-${index}`, source_name: `p${index}.pdf`, status: 'completed', progress: 100,
    });
  }
  state.taskPage = 1;
  context.__renderTasks();
  const page1Count = node('task-list').children.length;
  const pagerVisible = !node('task-pager').hidden;
  const pagerText = node('page-info').textContent;
  state.taskPage = 2;
  context.__renderTasks();
  const page2Count = node('task-list').children.length;

  process.stdout.write(JSON.stringify({
    fetchCalls,
    kinds: state.transformations.map((item) => item.kind),
    capabilityCount: state.capabilities.length,
    operationCount: state.operations.length,
    resultName: state.operations[0] ? state.operations[0].result_name : null,
    ocrReason: state.ocrCapability ? state.ocrCapability.reason : null,
    ocrText: node('ocr-status').textContent,
    matrixRows: rows,
    matrixGroupTitles: groupTitles,
    capSummary: node('cap-summary').innerHTML,
    operationOptions: node('operation-select').options.map((option) => option.value),
    operationGroups: node('operation-select').children
      .filter((child) => child.tagName === 'optgroup')
      .map((group) => group.label),
    capabilitiesLoaded: state.capabilitiesLoaded,
    pollDelays: [0, 1, 2, 3, 4, 10].map((n) => context.__pollDelay(n)),
    maxPollFailures: context.__MAX,
    pollFailures: state.pollFailures,
    taskButtons: buttons,
    understandingMarkdown,
    targetOptions,
    targetInfoParts,
    terminalTaskButtons: completedButtons,
    filterGroups: filters,
    taskCountText,
    selectedAfterAll,
    batchVisible,
    batchCountText: countText,
    batchDownloadEnabled: downloadEnabled,
    page1Count,
    page2Count,
    pagerVisible,
    pagerText,
    understandingInitial: state.understanding,
    exportDisabled: node('understand-export').disabled,
  }));
});
