/* 前端共享内核：浏览器页面（app.js）使用的纯逻辑与常量。
 *
 * 只放零 DOM 依赖的部分；视图代码留在 app.js。
 * 文案、别名、阈值、状态判定、错误信息拼装统一放这里。
 */
(function (global) {
  const ALIASES = { jpeg: 'jpg', tif: 'tiff', htm: 'html', text: 'txt', markdown: 'md', yml: 'yaml', heif: 'heic', docm: 'docx', dotx: 'docx', xlsm: 'xlsx', xltx: 'xlsx', pptm: 'pptx', ppsx: 'pptx', potx: 'pptx', cr2: 'raw', cr3: 'raw', crw: 'raw', nef: 'raw', nrw: 'raw', arw: 'raw', srf: 'raw', sr2: 'raw', srw: 'raw', orf: 'raw', ori: 'raw', rw2: 'raw', rwl: 'raw', rwz: 'raw', raf: 'raw', pef: 'raw', dng: 'raw', kdc: 'raw', k25: 'raw', dcr: 'raw', mef: 'raw', mrw: 'raw', erf: 'raw', x3f: 'raw', iiq: 'raw', '3fr': 'raw', ari: 'raw', bay: 'raw', fff: 'raw', mos: 'raw' };

  const QUALITY_TEXT = { lossless: '无损', high: '高保真', best_effort: '尽力还原' };

  const ARTIFACT_KIND_TEXT = {
    reflow: '可编辑',
    mixed: '部分定位',
    fixed: '保留原版式',
    raster: '整页图片',
  };

  const KIND_LABEL = {
    conversion: '格式转换',
    operation: '文档操作',
    ocr: 'OCR',
  };

  const STATUS_TEXT = {
    pending: '等待中',
    running: '处理中',
    completed: '已完成',
    failed: '失败',
    expired: '结果已过期',
  };

  const TERMINAL = ['completed', 'failed', 'expired'];
  const TASK_PAGE_SIZE = 5;
  const POLL_INTERVAL = 800;
  const MAX_POLL_FAILURES = 8;
  const MAX_POLL_DELAY = 8000;

  function formatOf(name) {
    const ext = String(name).split('.').pop().toLowerCase();
    return ALIASES[ext] || ext;
  }

  function isTerminal(task) {
    return TERMINAL.includes(task.status);
  }

  function pollDelay(failures) {
    return Math.min(POLL_INTERVAL * (2 ** failures), MAX_POLL_DELAY);
  }

  function formatSize(bytes) {
    if (!bytes && bytes !== 0) return '—';
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1048576) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / 1048576).toFixed(1)} MB`;
  }

  /** 统一错误信封 → 可读文案；401 单独提示重新带 token 打开。 */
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

  /** 从 Content-Disposition 取文件名：优先 RFC 5987 的 filename*，兼容普通 filename="xxx"。 */
  function dispositionFilename(disposition) {
    const header = String(disposition || '');
    const encoded = header.match(/filename\*\s*=\s*[^']*'[^']*'([^;]+)/i);
    if (encoded) {
      const value = encoded[1].trim().replace(/^"|"$/g, '');
      try {
        return decodeURIComponent(value);
      } catch (error) {
        return value;
      }
    }
    const plain = header.match(/filename\s*=\s*(?:"([^"]*)"|([^;]+))/i);
    if (!plain) return '';
    return (plain[1] ?? plain[2] ?? '').trim().replace(/^"|"$/g, '');
  }

  /** 与服务端 created_at 同格式的当前时间（UTC + 微秒 + 偏移），用于乐观插入的任务。
   *  offsetMs 让同批提交的任务按提交顺序递增，与服务端逐个建任务的时钟方向一致。 */
  function nowIso(offsetMs = 0) {
    const [head, tail] = new Date(Date.now() + offsetMs).toISOString().split('.');
    return `${head}.${tail.replace('Z', '').padEnd(6, '0')}+00:00`;
  }

  /** 最新创建的任务排最前；缺 created_at 的排最后，不干扰其余顺序。 */
  function newestFirst(a, b) {
    return String(b.created_at || '').localeCompare(String(a.created_at || ''));
  }

  /** 任务页签归属：文档操作任务只在文档操作页签展示，其余（格式转换/OCR 流水线）归格式转换。 */
  function taskScope(task) {
    return task && (task.kind === 'operation' || task.operation) ? 'ops' : 'convert';
  }

  /** 按页签过滤任务列表（返回数组，不修改原集合）。 */
  function tasksForScope(tasks, scope) {
    return [...tasks].filter((task) => taskScope(task) === scope);
  }

  /** 按筛选条件取任务；failed 含 expired（终态失败），默认按创建时间倒序（最新在最前）。 */
  function filteredTasks(tasks, filter, { sortByCreated = true } = {}) {
    const all = [...tasks.values()];
    const picked = all.filter((task) => {
      if (filter === 'all') return true;
      if (filter === 'active') return !isTerminal(task);
      if (filter === 'failed') return task.status === 'failed' || task.status === 'expired';
      return task.status === filter;
    });
    return sortByCreated ? picked.sort(newestFirst) : picked;
  }

  /** 任务列表分页：返回当前页应显示的任务与总页数。 */
  function paginate(tasks, page, pageSize = TASK_PAGE_SIZE) {
    const pageCount = Math.max(1, Math.ceil(tasks.length / pageSize));
    const current = Math.min(Math.max(1, page), pageCount);
    const start = (current - 1) * pageSize;
    return { pageCount, page: current, shown: tasks.slice(start, start + pageSize) };
  }

  /** 按源格式族聚合转换能力：图片格式合并成一行，避免 PNG/JPG/BMP 各占一行。 */
  const IMAGE_FORMATS = new Set(['png', 'jpg', 'jpeg', 'bmp', 'tiff', 'tif', 'webp', 'gif', 'ico', 'heic', 'avif', 'psd', 'raw']);
  const IMAGE_EXPORT_SOURCES = new Set(['png', 'jpg', 'bmp', 'tiff', 'webp', 'gif', 'ico', 'heic', 'avif', 'psd', 'raw']);
  const IMAGE_EXPORT_TARGETS = new Set(['png', 'jpg', 'bmp', 'tiff', 'webp', 'gif', 'ico', 'heic', 'avif']);
  const SOURCE_ORDER = ['图片', 'HEIC', 'RAW', 'PDF', 'DOCX', 'DOC', 'ODT', 'ODS', 'ODP', 'RTF', 'MD', 'TXT', 'HTML', 'XML', 'XLSX', 'XLS', 'CSV', 'TSV', 'JSON', 'YAML', 'PPT', 'PPTX'];
  const TARGET_ORDER = ['PDF', 'DOCX', 'PPTX', 'RTF', 'MD', 'HTML', 'TXT', 'LATEX', 'XLSX', 'CSV', 'TSV', 'JSON', 'YAML', 'XML', 'PNG', 'JPG', 'WEBP', 'TIFF', 'BMP', 'GIF', 'ICO', 'AVIF', 'HEIC', 'JP2'];

  /** 目标格式分组与中文名：转换页的目标选择面板与能力中心共用。 */
  const TARGET_GROUPS = [
    { id: 'doc', label: '文档' },
    { id: 'text', label: '文本与发布' },
    { id: 'data', label: '表格与数据' },
    { id: 'image', label: '图片' },
  ];
  const TARGET_META = {
    pdf: { group: 'doc', label: 'PDF 文档' },
    docx: { group: 'doc', label: 'Word 文档' },
    pptx: { group: 'doc', label: 'PowerPoint 演示' },
    rtf: { group: 'doc', label: 'RTF 富文本' },
    md: { group: 'text', label: 'Markdown' },
    html: { group: 'text', label: 'HTML 网页' },
    txt: { group: 'text', label: '纯文本' },
    latex: { group: 'text', label: 'LaTeX' },
    xlsx: { group: 'data', label: 'Excel 工作簿' },
    csv: { group: 'data', label: 'CSV 表格' },
    tsv: { group: 'data', label: 'TSV 表格' },
    json: { group: 'data', label: 'JSON' },
    yaml: { group: 'data', label: 'YAML' },
    xml: { group: 'data', label: 'XML' },
    png: { group: 'image', label: 'PNG 图像' },
    jpg: { group: 'image', label: 'JPG 图像' },
    webp: { group: 'image', label: 'WebP 图像' },
    tiff: { group: 'image', label: 'TIFF 图像' },
    bmp: { group: 'image', label: 'BMP 位图' },
    gif: { group: 'image', label: 'GIF 动图' },
    ico: { group: 'image', label: 'ICO 图标' },
    avif: { group: 'image', label: 'AVIF 图像' },
    heic: { group: 'image', label: 'HEIC 图像' },
    jp2: { group: 'image', label: 'JPEG 2000' },
  };
  const OP_CATEGORY_ORDER = ['页面与版面', '图片处理', '压缩与归档', '安全与表单', '内容编辑', '比较与分析', '数据抽取', '其他'];

  function targetMeta(target) {
    return TARGET_META[String(target || '').toLowerCase()] || {
      group: 'other',
      label: String(target || '').toUpperCase() || '其他',
    };
  }

  function capFamily(source) {
    return IMAGE_FORMATS.has(source) ? '图片' : (source || '其他').toUpperCase();
  }

  function rankOf(list, value) {
    const index = list.indexOf(value);
    return index === -1 ? list.length : index;
  }

  /** 把转换能力聚合成 [{family, targets:[{target, item}]}]，同族目标去重且可用优先。 */
  function groupConversions(items) {
    const byFamily = new Map();
    for (const item of items) {
      const family = capFamily(item.source);
      if (!byFamily.has(family)) byFamily.set(family, new Map());
      const targets = byFamily.get(family);
      const key = item.target || '—';
      const previous = targets.get(key);
      if (!previous || (!previous.available && item.available)) targets.set(key, item);
    }
    return [...byFamily.keys()]
      .sort((a, b) => rankOf(SOURCE_ORDER, a) - rankOf(SOURCE_ORDER, b) || a.localeCompare(b))
      .map((family) => ({
        family,
        targets: [...byFamily.get(family).entries()]
          .sort(([a], [b]) => rankOf(TARGET_ORDER, a.toUpperCase()) - rankOf(TARGET_ORDER, b.toUpperCase())
            || a.localeCompare(b))
          .map(([target, item]) => ({ target, item })),
      }));
  }

  /** 提交时间：时分用于表格，完整时间放 title；两端共用，避免时间格式漂移。 */
  function taskTime(createdAt) {
    if (!createdAt) return { short: '', full: '' };
    const date = new Date(createdAt);
    if (Number.isNaN(date.getTime())) return { short: '', full: '' };
    const pad = (value) => String(value).padStart(2, '0');
    return { short: `${pad(date.getHours())}:${pad(date.getMinutes())}`, full: date.toLocaleString() };
  }

  /** 产物形态文案与说明：只在纯逻辑内核计算，DOM 层只负责挂载。 */
  function artifactView(task) {
    const kind = task && task.artifact_kind ? String(task.artifact_kind) : '';
    const label = ARTIFACT_KIND_TEXT[kind] || '';
    if (!label) return { kind: '', label: '', meta: '', hint: '' };
    const metaParts = [];
    if (task.textbox_ratio !== null && task.textbox_ratio !== undefined) {
      metaParts.push(`文本框 ${Math.round(Number(task.textbox_ratio) * 100)}%`);
    }
    if (task.table_count !== null && task.table_count !== undefined) {
      metaParts.push(`表格 ${task.table_count}`);
    }
    if (task.page_count_match === true) {
      metaParts.push(task.source_pages ? `页数一致(${task.source_pages}页)` : '页数一致');
    } else if (task.page_count_match === false) {
      const pair = task.source_pages != null && task.output_pages != null
        ? `：源 ${task.source_pages} / 出 ${task.output_pages} 页` : '';
      metaParts.push(`页数不一致${pair}`);
    } else {
      metaParts.push('页数未核验');
    }
    // 用户没选「保留原版式」却拿到固定/整页图产物时给出明确提示（含自动模式页数回退）。
    let hint = '';
    if (task.layout !== 'fixed' && kind === 'fixed') {
      hint = '未选保留原版式，产物自动落版/回退为文本框定位：文字可改但不随段落重排（页数或版面守护、单页多栏保护均可能触发）。';
    } else if (task.layout !== 'fixed' && kind === 'raster') {
      hint = '未选保留原版式，产物自动回退为整页图片：文字不可直接编辑。';
    }
    return { kind, label, meta: metaParts.join(' · '), hint };
  }

  /** 任务行视图模型：文案、编号、进度、备注只在这里算一次，两端只管渲染。 */
  function taskViewModel(task, number) {
    const terminal = isTerminal(task);
    const progress = Number(task.progress) || 0;
    const time = taskTime(task.created_at);
    const artifact = task.status === 'completed' ? artifactView(task) : {
      kind: '', label: '', meta: '', hint: '',
    };
    const notes = [];
    if (task.current_stage) notes.push(`阶段：${task.current_stage}`);
    if (task.stages && task.stages.length) {
      const done = task.stages.filter((stage) => stage.status === 'completed').length;
      notes.push(`阶段 ${done}/${task.stages.length}`);
    }
    if (task.cancel_requested) notes.push('已请求取消');
    if (task.error) notes.push(`${task.error_code ? `[${task.error_code}] ` : ''}${task.error}`);
    // 文档操作任务没有源/目标格式对，直接显示操作名；格式转换任务仍显示格式与时间。
    const detail = task.operation
      ? `文档操作 · ${task.operation_label || task.operation}${time.short ? ` · ${time.short}` : ''}`
      : `${(task.source_format || '?').toUpperCase()} → ${(task.target_format || '?').toUpperCase()}${time.short ? ` · ${time.short}` : ''}`;
    return {
      id: task.id,
      number: number == null ? null : String(number),
      name: task.source_name || task.id,
      detail,
      timeFull: time.full,
      resultName: task.result_name || '',
      status: task.status,
      statusText: STATUS_TEXT[task.status] || task.status,
      progress,
      progressText: `${progress}%`,
      progressState: task.status === 'completed'
        ? 'done'
        : (task.status === 'failed' || task.status === 'expired') ? 'fail' : '',
      notes: notes.join(' · ') || '—',
      artifactKind: artifact.kind,
      artifactText: artifact.label,
      artifactMeta: artifact.meta,
      artifactHint: artifact.hint,
      hasError: Boolean(task.error),
      terminal,
      selectable: terminal,
      deletable: terminal,
      resumable: Boolean(task.resumable),
      cancelable: !terminal && !task.cancel_requested,
    };
  }

  global.ConvertCore = {
    QUALITY_TEXT,
    ARTIFACT_KIND_TEXT,
    KIND_LABEL,
    STATUS_TEXT,
    TASK_PAGE_SIZE,
    POLL_INTERVAL,
    MAX_POLL_FAILURES,
    MAX_POLL_DELAY,
    IMAGE_EXPORT_SOURCES,
    IMAGE_EXPORT_TARGETS,
    TARGET_GROUPS,
    TARGET_META,
    OP_CATEGORY_ORDER,
    targetMeta,
    formatOf,
    isTerminal,
    pollDelay,
    formatSize,
    errorMessage,
    apiErrorMessage,
    dispositionFilename,
    nowIso,
    newestFirst,
    taskTime,
    taskViewModel,
    artifactView,
    taskScope,
    tasksForScope,
    filteredTasks,
    paginate,
    groupConversions,
  };
})(window);
