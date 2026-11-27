/* 文档操作参数定义：网页版（app.js）与桌面版（desktop.js）共用。
 * 新增/调整操作参数只改这一处，避免两个前端各自维护导致漂移。
 * type: 'text' | 'number' | 'select'；select 用 options 的 [值, 显示文案] 二维数组。
 */
const OPERATION_FIELDS = {
  add_page_numbers: [
    { key: 'position', label: '位置', type: 'select', options: [['bottom', '底部'], ['top', '顶部']], default: 'bottom' },
    { key: 'start', label: '起始页码', type: 'number', default: '1', min: 0, max: 99999 },
  ],
  rotate_pdf: [
    { key: 'angle', label: '旋转角度', type: 'select', options: [['90', '顺时针 90°'], ['180', '180°'], ['270', '顺时针 270°']], default: '90' },
  ],
  crop_pdf: [
    { key: 'left', label: '左 %', type: 'number', default: '0', min: 0, max: 40 },
    { key: 'right', label: '右 %', type: 'number', default: '0', min: 0, max: 40 },
    { key: 'top', label: '上 %', type: 'number', default: '0', min: 0, max: 40 },
    { key: 'bottom', label: '下 %', type: 'number', default: '0', min: 0, max: 40 },
  ],
  add_watermark: [
    { key: 'text', label: '水印文字', type: 'text', default: '内部资料' },
    { key: 'opacity', label: '透明度 %', type: 'number', default: '15', min: 1, max: 100 },
  ],
  remove_watermark: [
    { key: 'text', label: '水印文字（留空自动识别，可逗号分隔多个）', type: 'text', default: '' },
  ],
  encrypt_pdf: [
    { key: 'user_pw', label: '打开密码', type: 'text', default: '' },
    { key: 'owner_pw', label: '权限密码（可选）', type: 'text', default: '' },
  ],
  decrypt_pdf: [
    { key: 'password', label: 'PDF 密码', type: 'text', default: '' },
  ],
  redact_pdf: [
    { key: 'text', label: '要删除的文本（逗号分隔）', type: 'text', default: '' },
  ],
  smart_redact: [
    { key: 'types', label: '脱敏类型（留空=全部）', type: 'text', default: '' },
  ],
  fill_pdf_form: [
    { key: 'fields', label: '字段 JSON（如 {"姓名":"张三"}）', type: 'text', default: '' },
  ],
  optimize_pdf: [
    { key: 'level', label: '压缩档位', type: 'select', options: [['low', '轻度（画质优先）'], ['medium', '均衡'], ['high', '强力（体积优先）']], default: 'medium' },
  ],
  compare_pdf: [
    { key: 'context_lines', label: '差异上下文行数', type: 'number', default: '3', min: 0, max: 20 },
  ],
  enhance_scan: [
    { key: 'threshold', label: '二值化阈值（0=只增强对比度）', type: 'number', default: '180', min: 0, max: 255 },
  ],
  edit_pages: [
    { key: 'action', label: '操作', type: 'select', options: [['delete', '删除这些页'], ['extract', '仅保留这些页'], ['reorder', '按此顺序重排']], default: 'extract' },
    { key: 'pages', label: '页码（如 1-3,5）', type: 'text', default: '' },
  ],
  quality_report: [
    { key: 'dpi', label: '渲染倍率（1-3，越大越准）', type: 'number', default: '1', min: 1, max: 3 },
  ],
  extract_fields: [
    { key: 'template', label: '领域模板', type: 'select', options: [['invoice', '发票'], ['contract', '合同'], ['resume', '简历']], default: 'invoice' },
  ],
  classify_archive: [
    { key: 'min_fields', label: '判定阈值（命中字段数）', type: 'number', default: '2', min: 1, max: 10 },
  ],
};
