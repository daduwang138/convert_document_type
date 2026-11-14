const fs = require('fs');
const path = require('path');
const vm = require('vm');

const root = path.resolve(__dirname, '..', '..');
const source = fs.readFileSync(path.join(root, 'web', 'app.js'), 'utf8');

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
    this.classList = { add() {}, remove() {} };
  }
  appendChild(child) { this.children.push(child); return child; }
  append(...items) { this.children.push(...items); }
  addEventListener() {}
  remove() {}
  click() {}
  get innerHTML() { return this._innerHTML; }
  set innerHTML(value) { this._innerHTML = value; this.children = []; }
  get options() { return this.children; }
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
  if (!nodes.has(id)) nodes.set(id, new El());
  return nodes.get(id);
}

const fetchCalls = [];
const document = {
  getElementById: node,
  createElement: (tag) => new El(tag),
  body: new El('body'),
};

const context = {
  document,
  Option,
  console,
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
vm.runInContext(`${source}\n;globalThis.__state = state;`, context);

setImmediate(() => {
  const state = context.__state;
  const rows = node('matrix-body').children.map(
    (row) => row.children.map((cell) => cell.textContent)
  );
  process.stdout.write(JSON.stringify({
    fetchCalls,
    kinds: state.transformations.map((item) => item.kind),
    capabilityCount: state.capabilities.length,
    operationCount: state.operations.length,
    resultName: state.operations[0] ? state.operations[0].result_name : null,
    ocrReason: state.ocrCapability ? state.ocrCapability.reason : null,
    ocrText: node('ocr-status').textContent,
    matrixRows: rows,
    operationOptions: node('operation-select').options.map((option) => option.value),
    capabilitiesLoaded: state.capabilitiesLoaded,
  }));
});
