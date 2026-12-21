const {
  QUALITY_TEXT: QUALITY,
  KIND_LABEL,
  TASK_PAGE_SIZE,
  POLL_INTERVAL,
  MAX_POLL_FAILURES,
  MAX_POLL_DELAY,
  TARGET_GROUPS,
  OP_CATEGORY_ORDER,
  targetMeta,
  formatOf,
  IMAGE_EXPORT_SOURCES,
  IMAGE_EXPORT_TARGETS,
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

/* ==========================================================================
   1. 请求层与启动
   ========================================================================== */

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

/* ==========================================================================
   2. 状态与 DOM 引用
   ========================================================================== */

const state = {
  transformations: [],
  capabilities: [],
  capabilitiesLoaded: false,
  capabilitiesError: null,
  ocrCapability: null,
  operations: [],
  operationFiles: [],
  operationCategory: 'all',
  operationQuery: '',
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
  capKind: 'all',
};

const $ = (id) => document.getElementById(id);

const dropzone = $('dropzone');
const fileInput = $('file-input');
const fileList = $('file-list');
const fileSummary = $('file-summary');
const clearFilesBtn = $('clear-files');
const targetSelect = $('target-select');
const targetGallery = $('target-gallery');
const pdfPassword = $('pdf-password');
const pdfPasswordField = $('pdf-password-field');
const targetInfo = $('target-info');
const layoutField = $('layout-field');
const layoutRadios = layoutField ? [...layoutField.querySelectorAll('input[name="layout-mode"]')] : [];
const imageExportField = $('image-export-field');
const convertBtn = $('convert-btn');
const convertBtnLabel = $('convert-btn-label');
const hint = $('hint');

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

const operationSelect = $('operation-select');
const operationInput = $('operation-files');
const operationPick = $('operation-pick');
const operationRun = $('operation-run');
const operationFilesLabel = $('operation-files-label');
const operationFileList = $('operation-file-list');
const operationHint = $('operation-hint');
const operationParams = $('operation-params');
const operationDropzone = $('operation-dropzone');
const opSearch = $('op-search');
const opCategories = $('op-categories');
const opList = $('op-list');
const opTitle = $('op-title');
const opDesc = $('op-desc');
const opCategoryBadge = $('op-category-badge');
const opAvailability = $('op-availability');
const opRequirement = $('op-requirement');
const opResult = $('op-result');
const ocrStatusNode = $('ocr-status');

const capSummary = $('cap-summary');
const capSearch = $('cap-search');
const capOnlyAvailable = $('cap-only-available');
const capKindFilter = $('cap-kind-filter');
const capResultCount = $('cap-result-count');
const matrixBody = $('matrix-body');

const IMAGE_PRESET_LABELS = {
  custom: '自定义', web: '网页压缩', ecommerce: '电商主图',
  idphoto: '证件照', print: '打印高质量', scan: '扫描归档', screenshot: '截图/线条图',
};
const IMAGE_PRESETS = {
  web: {
    quality: '80', target_size_kb: '', width: '1920', height: '1920', dpi: '',
    rotate: '0', flip: 'none', background: 'keep', color_mode: 'auto',
    chroma_subsampling: '420', metadata: 'strip',
    bit_depth: 'auto', palette_colors: '256', dither: 'true', tiff_compression: 'lzw',
    frames: 'all', ico_multi_size: 'false', icc: 'strip',
  },
  ecommerce: {
    quality: '90', target_size_kb: '', width: '1200', height: '1200', dpi: '',
    rotate: '0', flip: 'none', background: 'white', color_mode: 'rgb',
    chroma_subsampling: '444', metadata: 'strip',
    bit_depth: 'auto', palette_colors: '256', dither: 'true', tiff_compression: 'lzw',
    frames: 'all', ico_multi_size: 'false', icc: 'strip',
  },
  idphoto: {
    quality: '95', target_size_kb: '', width: '', height: '', dpi: '300',
    rotate: '0', flip: 'none', background: 'white', color_mode: 'rgb',
    chroma_subsampling: '444', metadata: 'strip',
    bit_depth: 'auto', palette_colors: '256', dither: 'true', tiff_compression: 'lzw',
    frames: 'all', ico_multi_size: 'false', icc: 'strip',
  },
  print: {
    quality: '100', target_size_kb: '', width: '', height: '', dpi: '300',
    rotate: '0', flip: 'none', background: 'keep', color_mode: 'auto',
    chroma_subsampling: '444', metadata: 'keep',
    bit_depth: 'auto', palette_colors: '256', dither: 'true', tiff_compression: 'lzw',
    frames: 'all', ico_multi_size: 'false', icc: 'keep',
  },
  scan: {
    quality: '95', target_size_kb: '', width: '', height: '', dpi: '300',
    rotate: '0', flip: 'none', background: 'white', color_mode: 'gray',
    chroma_subsampling: '422', metadata: 'strip',
    bit_depth: 'auto', palette_colors: '256', dither: 'true', tiff_compression: 'lzw',
    frames: 'all', ico_multi_size: 'false', icc: 'strip',
  },
  screenshot: {
    quality: '95', target_size_kb: '', width: '', height: '', dpi: '',
    rotate: '0', flip: 'none', background: 'keep', color_mode: 'auto',
    chroma_subsampling: '444', metadata: 'strip',
    bit_depth: 'auto', palette_colors: '256', dither: 'true', tiff_compression: 'lzw',
    frames: 'all', ico_multi_size: 'false', icc: 'keep',
  },
};
const IMAGE_FIELD_IDS = {
  quality: 'img-quality', target_size_kb: 'img-target-kb', width: 'img-width',
  height: 'img-height', dpi: 'img-dpi', rotate: 'img-rotate', flip: 'img-flip',
  background: 'img-background', color_mode: 'img-color-mode',
  chroma_subsampling: 'img-subsampling', metadata: 'img-metadata',
  bit_depth: 'img-bit-depth', palette_colors: 'img-palette-colors', dither: 'img-dither',
  tiff_compression: 'img-tiff-compression', frames: 'img-frames',
  ico_multi_size: 'img-ico-multi-size', icc: 'img-icc',
};

const OPERATION_BLURB = {
  add_page_numbers: '在指定位置添加页码，可设置起始页码与样式。',
  add_watermark: '给 PDF 叠加文字或图片水印，可调整透明度、角度与颜色。',
  classify_archive: '按内容自动识别单据类型并整理归档。',
  content_cleanup: '按模式清除水印、指定文本或自动脱敏。',
  crop_pdf: '按百分比裁掉页面四边，适合去掉扫描黑边。',
  extract_fields: '从发票、合同、简历中抽取关键字段并输出 JSON。',
  fill_pdf_form: '填写 PDF 表单字段并另存为新文件。',
  image_collage: '把多张图片合成为网格、纵向或横向长图。',
  images_to_pdf: '把多张图片按顺序合并为一个 PDF。',
  invoice_ledger: '批量识别发票并汇总为 Excel 台账。',
  manage_pages: '合并、删除、提取、重排、插空白页、N-up、纠偏与书签管理。',
  merge_documents: 'Word/PPT/Excel/图片/PDF 混合合并为一份带书签的 PDF。',
  merge_documents_images: '按同一页序逐页导出 PNG/JPG 并打包为 ZIP。',
  merge_presentation: '多份 PPT/PPTX 合并为一份可编辑 PPTX。',
  merge_word: '多份 Word 合并为一份保留样式的 DOCX。',
  pdf_annotations: '导出 PDF 批注清单为 JSON，便于审阅与统计。',
  pdf_compare: '对比两份 PDF 并输出差异报告或质量评分。',
  pdf_edit_content: '按块修改文字、图片、签名，或处理批注与表单。',
  pdf_edit_text: '查找并近似等长替换 PDF 文字。',
  pdf_optimize: '压缩体积，或做 PDF-A、扫描增强优化。',
  pdf_outline: '按标题层级生成 PDF 大纲目录。',
  pdf_password: '给 PDF 加密或解除打开密码。',
  rotate_pdf: '把页面旋转 90、180 或 270 度。',
  split_pdf: '把 PDF 按页拆分为 ZIP。',
};

const CATEGORY_ICONS = {
  页面与版面: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="3" width="16" height="18" rx="2"/><path d="M8 8h8M8 12h8M8 16h5"/></svg>',
  图片处理: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="M21 15l-5-4-6 5-3-2-4 4"/></svg>',
  压缩与归档: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M4 7a2 2 0 012-2h12a2 2 0 012 2v10a2 2 0 01-2 2H6a2 2 0 01-2-2z"/><path d="M10 5v14M12 8h2M12 12h2M12 16h2"/></svg>',
  安全与表单: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3l7 3v6c0 4.5-3 7.5-7 9-4-1.5-7-4.5-7-9V6z"/><path d="M9 12l2 2 4-4"/></svg>',
  内容编辑: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M4 20h4l10-10-4-4L4 16z"/><path d="M13 7l4 4"/></svg>',
  比较与分析: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M4 6h7M4 12h7M4 18h7M13 6h7M13 12h7M13 18h7"/></svg>',
  数据抽取: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M4 5h16v14H4z"/><path d="M4 10h16M10 10v9"/></svg>',
  其他: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><circle cx="12" cy="12" r="3"/><path d="M12 3v3M12 18v3M3 12h3M18 12h3M5.6 5.6l2.1 2.1M16.3 16.3l2.1 2.1M18.4 5.6l-2.1 2.1M7.7 16.3l-2.1 2.1"/></svg>',
};

/* ==========================================================================
   3. 通用工具
   ========================================================================== */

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
    ok.className = 'btn btn-primary btn-small'; ok.textContent = '确认';
    ok.onclick = () => { finish(true); };
    const cancel = document.createElement('button');
    cancel.className = 'btn btn-ghost btn-small'; cancel.textContent = '取消';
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

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function fileKey(file) {
  return `${file.name}:${file.size}:${file.lastModified}:${file.type}`;
}

/* ==========================================================================
   4. 格式转换工作区
   ========================================================================== */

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

function clearFiles() {
  if (!state.files.length) return;
  state.files = [];
  renderFiles();
  renderTargets();
}

function renderFiles() {
  fileList.innerHTML = '';
  const totalBytes = state.files.reduce((sum, file) => sum + (file.size || 0), 0);
  if (fileSummary) {
    fileSummary.textContent = state.files.length
      ? `已添加 ${state.files.length} 个文件 · 共 ${humanSize(totalBytes)}`
      : '尚未添加文件';
  }
  if (clearFilesBtn) clearFilesBtn.hidden = !state.files.length;
  if (dropzone) dropzone.classList.toggle('has-files', state.files.length > 0);
  const hasPdf = state.files.some((file) => formatOf(file.name) === 'pdf');
  if (pdfPasswordField) pdfPasswordField.hidden = !hasPdf;
  if (!hasPdf && pdfPassword) pdfPassword.value = '';

  state.files.forEach((file, index) => {
    const item = el('li', 'file-item');
    const ext = el('span', 'file-ext', formatOf(file.name));
    const name = el('span', 'file-name', file.name);
    name.title = file.name;
    const size = el('span', 'file-size', humanSize(file.size));
    const remove = el('button', 'remove-btn', '×');
    remove.type = 'button';
    remove.title = '移除';
    remove.setAttribute('aria-label', `移除 ${file.name}`);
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

let targetGalleryEntries = [];

function paintTargetGallery() {
  if (!targetGallery) return;
  targetGallery.innerHTML = '';
  if (!targetGalleryEntries.length) return;

  const groups = new Map(TARGET_GROUPS.map((group) => [group.id, group]));
  const extraTargets = targetGalleryEntries.filter((entry) => !groups.has(entry.meta.group));
  if (extraTargets.length) groups.set('other', { id: 'other', label: '其他格式' });

  for (const group of groups.values()) {
    const entries = targetGalleryEntries.filter((entry) => entry.meta.group === group.id);
    if (!entries.length) continue;
    const section = el('section', 'target-group');
    section.appendChild(el('h3', 'target-group-title', group.label));
    const grid = el('div', 'target-grid');
    for (const entry of entries) {
      const card = el('button', 'target-card');
      card.type = 'button';
      card.dataset.target = entry.target;
      card.setAttribute('role', 'radio');
      card.setAttribute('aria-checked', String(state.target === entry.target));
      card.classList.toggle('active', state.target === entry.target);
      card.disabled = !entry.enabled;
      if (!entry.enabled) card.classList.add('unavailable');

      const badge = el('span', 'target-ext', entry.target.toUpperCase());
      const copy = el('span', 'target-copy');
      copy.appendChild(el('strong', 'target-name', entry.meta.label));
      const noteText = entry.enabled
        ? (entry.primary && QUALITY[entry.primary.quality] ? QUALITY[entry.primary.quality] : '可用')
        : '当前不可用';
      copy.appendChild(el('small', 'target-note', noteText));
      card.append(badge, copy);
      if (!entry.enabled) {
        card.title = entry.primary?.reason || '当前不可用';
      } else {
        card.title = `${entry.meta.label}（${entry.target.toUpperCase()}）`;
      }
      card.addEventListener('click', () => selectTarget(entry.target));
      grid.appendChild(card);
    }
    section.appendChild(grid);
    targetGallery.appendChild(section);
  }
}

function paintTargetPlaceholder(message, isError = false) {
  targetGalleryEntries = [];
  if (targetGallery) {
    targetGallery.innerHTML = '';
    const empty = el('div', `target-empty${isError ? ' is-error' : ''}`);
    empty.appendChild(el('strong', '', message));
    empty.appendChild(el('span', '', '添加文件后，会自动筛选当前文件共同支持的输出格式。'));
    targetGallery.appendChild(empty);
  }
}

function selectTarget(target) {
  if (!target) return;
  state.target = target;
  if (targetSelect) targetSelect.value = target;
  if (convertBtnLabel) convertBtnLabel.textContent = `开始转换为 ${target.toUpperCase()}`;
  paintTargetGallery();
  renderTargetInfo();
  setHint('');
}

function renderTargets() {
  targetSelect.innerHTML = '';

  const showPlaceholder = (message, { hintText = message, isError = false } = {}) => {
    targetSelect.appendChild(new Option(message, ''));
    targetSelect.disabled = true;
    state.target = '';
    convertBtn.disabled = true;
    if (convertBtnLabel) convertBtnLabel.textContent = '开始转换';
    targetInfo.hidden = true;
    if (layoutField) layoutField.hidden = true;
    renderImageExportField();
    paintTargetPlaceholder(message, isError);
    setHint(hintText, isError);
  };

  if (!state.capabilitiesLoaded) {
    const message = state.capabilitiesError || '正在加载转换能力…';
    showPlaceholder(message, { isError: Boolean(state.capabilitiesError) });
    return;
  }
  if (!state.files.length) {
    showPlaceholder('请先添加文件', { hintText: '添加文件后选择目标格式，即可开始本地转换' });
    return;
  }

  const sources = [...new Set(state.files.map((file) => formatOf(file.name)))];
  const unsupported = state.files
    .map((file) => file.name)
    .filter((name) => !state.capabilities.some((item) => item.source === formatOf(name)));
  const targets = targetsFor(state.files);

  if (!targets.length) {
    showPlaceholder('所选文件暂无共同的目标格式', {
      hintText: unsupported.length
        ? `暂不支持这些文件：${unsupported.join('、')}`
        : '所选文件组合暂无共同目标格式',
      isError: true,
    });
    return;
  }

  const previous = state.target;
  let firstEnabled = null;
  targetGalleryEntries = [];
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
    targetGalleryEntries.push({ target, enabled, primary, meta: targetMeta(target) });
  }

  const availableTargets = new Set(targets.filter((target) =>
    sources.every((source) => state.capabilities.some((item) =>
      item.target === target && item.source === source && item.available))
  ));
  state.target = availableTargets.has(previous) ? previous : (firstEnabled || '');
  targetSelect.value = state.target;
  targetSelect.disabled = !firstEnabled;
  convertBtn.disabled = !state.target || unsupported.length > 0;
  if (convertBtnLabel) {
    convertBtnLabel.textContent = state.target
      ? `开始转换为 ${state.target.toUpperCase()}`
      : '开始转换';
  }
  paintTargetGallery();
  setHint(
    unsupported.length
      ? `请先移除暂不支持的文件：${unsupported.join('、')}`
      : (!firstEnabled ? '当前文件组合没有可用目标格式' : ''),
    Boolean(unsupported.length) || !firstEnabled
  );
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

function renderImageExportField() {
  if (!imageExportField) return;
  const sources = [...new Set(state.files.map((file) => formatOf(file.name)))];
  const visible = Boolean(state.target)
    && IMAGE_EXPORT_TARGETS.has(state.target)
    && sources.length > 0
    && sources.every((source) => IMAGE_EXPORT_SOURCES.has(source));
  imageExportField.hidden = !visible;
  if (!visible) return;
  const background = $('img-background');
  const customWrap = $('img-bg-custom-wrap');
  if (background && customWrap) customWrap.hidden = background.value !== 'custom';
  const presetSelect = $('img-preset');
  const badge = $('image-preset-badge');
  if (presetSelect && badge) {
    badge.textContent = IMAGE_PRESET_LABELS[presetSelect.value] || '自定义';
  }
}

function applyImagePreset(name) {
  const preset = IMAGE_PRESETS[name];
  if (!preset) {
    renderImageExportField();
    return;
  }
  for (const [key, id] of Object.entries(IMAGE_FIELD_IDS)) {
    const node = $(id);
    if (node) node.value = preset[key];
  }
  renderImageExportField();
}

function appendImageExportOptions(form) {
  const addOptional = (name, id) => {
    const node = $(id);
    if (node && String(node.value).trim() !== '') form.append(name, String(node.value).trim());
  };
  const preset = $('img-preset');
  form.append('image_preset', preset ? preset.value : 'custom');
  addOptional('quality', 'img-quality');
  addOptional('target_size_kb', 'img-target-kb');
  addOptional('width', 'img-width');
  addOptional('height', 'img-height');
  addOptional('dpi', 'img-dpi');
  addOptional('rotate', 'img-rotate');
  addOptional('flip', 'img-flip');
  const background = $('img-background');
  const customColor = $('img-bg-custom');
  const backgroundValue = background ? background.value : 'keep';
  form.append(
    'background',
    backgroundValue === 'custom' && customColor ? customColor.value : backgroundValue
  );
  addOptional('color_mode', 'img-color-mode');
  addOptional('chroma_subsampling', 'img-subsampling');
  addOptional('metadata', 'img-metadata');
  addOptional('bit_depth', 'img-bit-depth');
  addOptional('palette_colors', 'img-palette-colors');
  addOptional('dither', 'img-dither');
  addOptional('tiff_compression', 'img-tiff-compression');
  addOptional('frames', 'img-frames');
  addOptional('ico_multi_size', 'img-ico-multi-size');
  addOptional('icc', 'img-icc');
}

function renderTargetInfo() {
  const target = state.target;
  renderLayoutField();
  renderImageExportField();
  const sources = [...new Set(state.files.map((file) => formatOf(file.name)))];
  const item = state.capabilities.find(
    (cap) => cap.target === target && sources.includes(cap.source)
  );
  if (!target || !item) {
    targetInfo.hidden = true;
    return;
  }
  targetInfo.hidden = false;
  $('ti-source').textContent = sources.join(' + ');
  $('ti-target').textContent = target.toUpperCase();
  $('ti-quality').textContent = QUALITY[item.quality] || item.quality || '';
  $('ti-quality').hidden = !item.quality;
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

targetSelect.addEventListener('change', () => selectTarget(targetSelect.value));

layoutRadios.forEach((radio) => {
  radio.addEventListener('change', () => {
    if (radio.checked) state.layout = radio.value;
  });
});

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
  if (imageExportField && !imageExportField.hidden) appendImageExportOptions(form);
  if (pdfPassword && pdfPassword.value) form.append('password', pdfPassword.value);

  const previousLabel = convertBtnLabel ? convertBtnLabel.textContent : '';
  convertBtn.disabled = true;
  if (convertBtnLabel) convertBtnLabel.textContent = '正在提交…';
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
    setHint(`已提交 ${taskIds.length} 个任务，可在下方查看进度`);
    renderTasks();
    state.pollFailures = 0;
    clearPolling();
    poll();
    if (convertBtnLabel) convertBtnLabel.textContent = previousLabel;
  } catch (error) {
    renderTargets();
    setHint(error.message, true);
    toast(error.message, true);
  }
}

/* ==========================================================================
   5. 任务列表与轮询
   ========================================================================== */

/* 文档操作任务的展示名：能力表里查操作中文名，查不到时由共享内核退回操作标识。 */
function withOperationLabel(task) {
  if (!task || !task.operation || task.operation_label) return task;
  const item = state.operations.find((entry) => entry.operation === task.operation);
  return item ? { ...task, operation_label: item.label } : task;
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

  const countMap = {
    all: allTasks.length,
    active: running,
    completed: allTasks.filter((task) => task.status === 'completed').length,
    failed: allTasks.filter((task) => task.status === 'failed' || task.status === 'expired').length,
  };
  taskFilter.querySelectorAll('.filter-btn').forEach((button) => {
    button.classList.toggle('active', button.dataset.filter === state.taskFilter);
    const badge = button.querySelector('.filter-count');
    if (badge) badge.textContent = String(countMap[button.dataset.filter] ?? 0);
  });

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
    taskList.appendChild(el('div', 'empty-state', '没有符合条件的任务'));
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

    // 列 6：阶段 / 取消请求 / 错误；一行放不下靠 title 看全文
    const notes = el('div', `task-notes${view.hasError ? ' failed' : ''}`, view.notes);
    notes.title = view.notes;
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
      ? '从左侧列表选择操作，添加文件并填写必要参数后即可执行，结果会直接下载。'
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

/* ==========================================================================
   8. 页签、事件与初始化
   ========================================================================== */

function activateTab(name) {
  const target = [...document.querySelectorAll('.tab-btn')].find((item) => item.dataset.tab === name);
  if (!target) return false;
  document.querySelectorAll('.tab-btn').forEach((item) => {
    const active = item === target;
    item.classList.toggle('active', active);
    item.setAttribute('aria-selected', String(active));
  });
  document.querySelectorAll('.tab-panel').forEach((panel) => {
    panel.classList.toggle('active', panel.dataset.tab === name);
  });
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