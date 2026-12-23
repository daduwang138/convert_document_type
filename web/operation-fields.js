/* 文档操作参数定义：浏览器页面（app.js）使用。
 * 新增/调整操作参数只改这一处，避免参数定义与后端 Form 字段漂移。
 * type: 'text' | 'number' | 'select'；select 用 options 的 [值, 显示文案] 二维数组。
 * 复合操作用 action / mode 分流，具体实现见 infrastructure/operations/ 下各处理模块
 * （pages / optimize / security / compare / extraction）。
 */
const OPERATION_FIELDS = {
  manage_pages: [
    { key: 'action', label: '动作', type: 'select', options: [['merge', '合并这些 PDF'], ['extract', '仅保留这些页'], ['delete', '删除这些页'], ['reorder', '按此顺序重排'], ['insert_blank', '在指定页后插入空白页'], ['remove_blank', '清理空白页'], ['nup', 'N-up 拼版（每张多页）'], ['poster', '海报打印（每页切成多张放大）'], ['deskew', '扫描页自动纠偏（倾斜页转正）'], ['toc', '编辑书签/目录']], default: 'merge' },
    { key: 'pages', label: '页码（如 1-3,5；插空白页时表示在这些页后插入；合并/清理空白页/N-up/海报时可留空；纠偏留空=全部页）', type: 'text', default: '' },
    { key: 'count', label: '每个位置插入的空白页数', type: 'number', default: '1', min: 1, max: 50, showWhen: { key: 'action', values: ['insert_blank'] } },
    { key: 'per_sheet', label: '每张纸拼几页', type: 'select', options: [['2', '2 页（1×2）'], ['4', '4 页（2×2）'], ['6', '6 页（3×2）'], ['9', '9 页（3×3）']], default: '2', showWhen: { key: 'action', values: ['nup'] } },
    { key: 'rows', label: '海报纵向切几行', type: 'number', default: '2', min: 1, max: 10, showWhen: { key: 'action', values: ['poster'] } },
    { key: 'cols', label: '海报横向切几列', type: 'number', default: '2', min: 1, max: 10, showWhen: { key: 'action', values: ['poster'] } },
    { key: 'overlap_mm', label: '瓦片重叠边（毫米）', type: 'number', default: '0', min: 0, max: 20, showWhen: { key: 'action', values: ['poster'] } },
    { key: 'toc', label: '书签 JSON（如 [{"title":"第一章","page":1,"level":1}]）', type: 'text', default: '', showWhen: { key: 'action', values: ['toc'] } },
  ],
  split_pdf: [],
  rotate_pdf: [
    { key: 'angle', label: '旋转角度', type: 'select', options: [['90', '顺时针 90°'], ['180', '180°'], ['270', '顺时针 270°']], default: '90' },
  ],
  crop_pdf: [
    { key: 'left', label: '左 %', type: 'number', default: '0', min: 0, max: 40 },
    { key: 'right', label: '右 %', type: 'number', default: '0', min: 0, max: 40 },
    { key: 'top', label: '上 %', type: 'number', default: '0', min: 0, max: 40 },
    { key: 'bottom', label: '下 %', type: 'number', default: '0', min: 0, max: 40 },
  ],
  add_page_numbers: [
    { key: 'position', label: '位置', type: 'select', options: [['bottom', '底部'], ['top', '顶部']], default: 'bottom' },
    { key: 'start', label: '起始页码', type: 'number', default: '1', min: 0, max: 99999 },
  ],
  add_watermark: [
    { key: 'text', label: '水印文字', type: 'text', default: '内部资料' },
    { key: 'opacity', label: '透明度 %', type: 'number', default: '15', min: 1, max: 100 },
  ],
  images_to_pdf: [],
  merge_documents: [
    { key: 'bookmark', label: '书签（每个来源一个一级书签）', type: 'select', options: [['on', '开启'], ['off', '关闭']], default: 'on' },
  ],
  merge_documents_images: [
    { key: 'format', label: '图片格式', type: 'select', options: [['png', 'PNG（无损）'], ['jpg', 'JPG（体积小）']], default: 'png' },
    { key: 'dpi', label: '分辨率 DPI（72–600）', type: 'number', default: '150', min: 72, max: 600 },
    { key: 'quality', label: 'JPG 质量（仅 JPG 生效）', type: 'number', default: '88', min: 30, max: 100 },
  ],
  merge_word: [],
  merge_presentation: [],
  image_collage: [
    { key: 'direction', label: '排列方式', type: 'select', options: [['grid', '网格（默认按张数开方）'], ['vertical', '纵向长图'], ['horizontal', '横向长图']], default: 'grid' },
    { key: 'columns', label: '列数（网格时生效，留空自动）', type: 'number', default: '', min: 1, max: 20 },
    { key: 'gap', label: '间距像素', type: 'number', default: '12', min: 0, max: 200 },
    { key: 'background', label: '底色（如 #ffffff / white / black）', type: 'text', default: '#ffffff' },
    { key: 'max_width', label: '成图最大宽度（像素）', type: 'number', default: '4000', min: 200, max: 20000 },
  ],
  pdf_optimize: [
    { key: 'mode', label: '方式', type: 'select', options: [['basic', '基础压缩'], ['strong', '强力压缩（图片重采样）'], ['pdfa', '转 PDF/A 归档'], ['enhance', '扫描件增强（去灰底）']], default: 'basic' },
    { key: 'level', label: '压缩强度（强力压缩时生效）', type: 'select', options: [['low', '轻度（画质优先）'], ['medium', '均衡'], ['high', '强力（体积优先）']], default: 'medium' },
    { key: 'threshold', label: '二值化阈值（扫描增强时生效，0=只增强对比度）', type: 'number', default: '180', min: 0, max: 255 },
  ],
  pdf_password: [
    { key: 'action', label: '动作', type: 'select', options: [['encrypt', '加密'], ['decrypt', '解除密码']], default: 'encrypt' },
    { key: 'user_pw', label: '打开密码（加密必填）', type: 'text', default: '' },
    { key: 'owner_pw', label: '权限密码（可选）', type: 'text', default: '' },
    { key: 'password', label: '现有密码（解密必填）', type: 'text', default: '' },
  ],
  content_cleanup: [
    { key: 'mode', label: '清理方式', type: 'select', options: [['watermark', '去水印（自动识别）'], ['text', '删除指定文字'], ['sensitive', '自动脱敏（证件/手机/卡号/邮箱）']], default: 'watermark' },
    { key: 'text', label: '水印文字 / 待删除文字（留空自动识别，逗号分隔多个）', type: 'text', default: '' },
    { key: 'types', label: '脱敏类型（留空=全部）', type: 'text', default: '' },
  ],
  fill_pdf_form: [
    { key: 'fields', label: '字段 JSON（如 {"姓名":"张三"}）', type: 'text', default: '' },
  ],
  pdf_edit_text: [
    { key: 'replacements', label: '替换 JSON（如 [{"old":"张三","new":"李四"}]；近似等长，长文本可能溢出）', type: 'text', default: '' },
  ],
  pdf_edit_content: [
    { key: 'action', label: '编辑动作', type: 'select', options: [['update_text', '改字'], ['delete_text', '删字'], ['replace_image', '换图（第 2 个文件为图片素材）'], ['insert_image', '贴图（第 2 个文件为图片素材）'], ['signature', '签名图（第 2 个文件为图片素材，默认最后一页底部居中）'], ['annotate', '批注（高亮/下划线/形状/便签/文本框）'], ['flatten_annotations', '批注扁平化（烧进页面）'], ['add_form_field', '新建表单字段'], ['update_form_field', '编辑已有表单字段']], default: 'update_text' },
    { key: 'replacements', label: '改字/删字 JSON（如 [{"old":"张三","new":"李四"}]；删字时 new 留空）', type: 'text', default: '', showWhen: { key: 'action', values: ['update_text', 'delete_text'] } },
    { key: 'fit', label: '长文本处理', type: 'select', options: [['shrink', '缩字号塞进原框（推荐）'], ['keep', '保留原字号（可能溢出）'], ['overflow', '允许溢出']], default: 'shrink', showWhen: { key: 'action', values: ['update_text'] } },
    { key: 'page', label: '页码（1 起；改字留空=全部页；签名留空=最后一页）', type: 'number', default: '', min: 1, max: 100000 },
    { key: 'rect', label: '区域 x0,y0,x1,y1（换图必填；签名/贴图/批注可替代坐标或按文字定位）', type: 'text', default: '', showWhen: { key: 'action', values: ['replace_image', 'insert_image', 'signature', 'annotate', 'add_form_field', 'update_form_field'] } },
    { key: 'x', label: '贴图/签名 x（pt）', type: 'number', default: '', min: 0, max: 100000, showWhen: { key: 'action', values: ['insert_image', 'signature'] } },
    { key: 'y', label: '贴图/签名 y（pt）', type: 'number', default: '', min: 0, max: 100000, showWhen: { key: 'action', values: ['insert_image', 'signature'] } },
    { key: 'width', label: '贴图/签名宽度（pt）', type: 'number', default: '', min: 1, max: 100000, showWhen: { key: 'action', values: ['insert_image', 'signature'] } },
    { key: 'anchor', label: '贴图/签名锚点', type: 'select', options: [['top-left', '左上'], ['center', '居中'], ['top-center', '上居中'], ['bottom-center', '下居中（签名默认）']], default: 'top-left', showWhen: { key: 'action', values: ['insert_image', 'signature'] } },
    { key: 'style', label: '批注样式', type: 'select', options: [['highlight', '高亮'], ['underline', '下划线'], ['strikeout', '删除线'], ['note', '便签'], ['freetext', '文本框'], ['rect', '矩形框'], ['circle', '椭圆框'], ['line', '直线']], default: 'highlight', showWhen: { key: 'action', values: ['annotate'] } },
    { key: 'content', label: '批注内容（便签/文本框用）', type: 'text', default: '', showWhen: { key: 'action', values: ['annotate'] } },
    { key: 'text', label: '按文字定位（批注时可用，替代 rect）', type: 'text', default: '', showWhen: { key: 'action', values: ['annotate'] } },
    { key: 'field_name', label: '表单字段名', type: 'text', default: '', showWhen: { key: 'action', values: ['add_form_field', 'update_form_field'] } },
    { key: 'field_type', label: '字段类型', type: 'select', options: [['text', '文本框'], ['checkbox', '复选框']], default: 'text', showWhen: { key: 'action', values: ['add_form_field'] } },
    { key: 'field_value', label: '字段值（复选框填 true/false）', type: 'text', default: '', showWhen: { key: 'action', values: ['add_form_field', 'update_form_field'] } },
  ],
  pdf_outline: [],
  pdf_annotations: [
    { key: 'pages', label: '页码范围（如 1-3,5；留空=全部页）', type: 'text', default: '' },
  ],
  pdf_compare: [
    { key: 'mode', label: '方式', type: 'select', options: [['diff', '文本差异报告'], ['score', '转换质量评分']], default: 'diff' },
    { key: 'context_lines', label: '差异上下文行数（差异报告时生效）', type: 'number', default: '3', min: 0, max: 20 },
    { key: 'dpi', label: '渲染倍率（评分时生效，1-3）', type: 'number', default: '1', min: 1, max: 3 },
  ],
  extract_fields: [
    { key: 'template', label: '领域模板', type: 'select', options: [['invoice', '发票'], ['contract', '合同'], ['resume', '简历']], default: 'invoice' },
  ],
  invoice_ledger: [],
  classify_archive: [
    { key: 'min_fields', label: '判定阈值（命中字段数）', type: 'number', default: '2', min: 1, max: 10 },
  ],
};
