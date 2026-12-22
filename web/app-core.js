/* 前端页面公共层：共享内核解构、请求与启动、状态与 DOM 引用、通用工具。
 * 与其它 app-*.js 同为经典脚本，由 index.html 按顺序加载并共享全局词法环境。 */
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
  dispositionFilename,
  taskScope: coreTaskScope,
  tasksForScope: coreTasksForScope,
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
  activeTab: 'convert',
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
const taskCard = $('task-card');
const taskTitle = $('task-title');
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
const tabOpTaskCount = $('tab-op-task-count');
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
