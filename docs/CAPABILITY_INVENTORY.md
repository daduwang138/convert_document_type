# 能力清单 · 还原度评级 · 优先级排序

> 生成日期：2026-12-11；最近核对：2026-12-20（能力矩阵 202 条；同步公开语料 111 份扩展保真/版式基线与收敛台账，PDF→Word 主指标已达标并冻结，复杂长尾按固定版式/原图保守保留）。2026-12-18 同步（能力矩阵 202 条，新增 ODS → XLSX/CSV、ODP → PPTX 与 `pdf_annotations` 批注清单导出；TSV/YAML/通用 XML 互通、OOXML 宏/放映格式别名、图片导出与像素格式 P1 及 P2 AVIF/HEIC 编码、PSD 合并图、相机 RAW 只读解码已落地）。数据来源全部来自代码实测（`build_converter_registry()` / `build_operation_registry()` / `Container.list_transformations`）与本仓库的真实样本门禁，不依赖人工记忆。
> 目标依据：`docs/PROJECT_GOALS.md`（所有者 2026-12-09 定稿）、`docs/PRODUCT_ROADMAP.md`、`docs/FEATURE_GAP.md`。
> 本文是**现状盘点与排序**，不是承诺清单；与代码冲突时以代码为准。

---

## 1. 总览

| 类别 | 数量 | 说明 |
|---|---|---|
| 格式转换 | **177** | 33 种源格式 → 24 种目标格式 |
| 文档操作 | **24** | 复合操作（一个入口多模式） |
| OCR 与版面分析 | 1 | 三引擎回退，含质量报告 |
| **能力矩阵合计** | **202** | 前端「能力中心」页的唯一数据源（`GET /api/transformations`） |

**还原度分布**（转换类 177 条）：

| 标签 | 条数 | 占比 | 含义 |
|---|---|---|---|
| `high` 高保真 | 122 | 69% | 内容与结构确定，输出可预期 |
| `lossless` 无损 | 37 | 21% | 像素/字节级不丢失 |
| `best_effort` 尽力还原 | 18 | 10% | 有损或依赖外部条件，**不保证版式** |

---

## 2. 格式转换能力清单（177 条）

### 2.1 文本层 PDF 为源（12 条）—— 核心场景

| 目标 | 还原度 | 实现 | 实测保真 |
|---|---|---|---|
| PDF → Word | **尽力还原** | `PdfToDocxConverter`（pdf2docx + 自研后处理，流式/固定双模式 + 页数守护） | 字符级召回 0.9995（52 份文本层）；36 主基线 flow 行位置 **0.9800** / 严格对齐 **0.9794**、fixed **0.9806 / 0.9813**；111 扩展 flow **0.9752 / 0.9685**、fixed **0.9756 / 0.9712**，页匹配均 1.0000；复杂长尾按台账保留原版式 |
| PDF → Markdown | 尽力还原 | `PdfToMarkdownConverter`（标题/列表/表格 + 栏级阅读顺序；内嵌图片以 data URI 按阅读顺序输出 `![PDF 图像](...)`）；默认 `model` 引擎走语义文档模型渲染（P1-08，`CONVERT_PDF_MARKUP_ENGINE=classic` 回退旧链路，见 `docs/baselines/20261231_p108_render_compare.md`） | 字符级召回 0.9992 |
| PDF → HTML | 高保真 | `PdfToHtmlConverter`：默认语义模式（段落/标题/列表/真表格，表格是真 `<table>`）；默认 `model` 引擎走语义文档模型渲染（`CONVERT_PDF_MARKUP_ENGINE=classic` 回退旧语义链路）；扫描件/稀薄文本层/乱码文本层自动 OCR（`OcrHtmlFallback`，与 PDF → Markdown 同口径判定文本层），无兜底时报「没有文本层」；`CONVERT_PDF_HTML_MODE=fixed` 切绝对定位保真模式（带字体/字号/颜色/`@page` 页尺寸，图片按原坐标绝对定位）；内嵌图片引用底图 + SMask 合成，data URI 自包含 | 段落级可读、可选中可检索、图片不丢失 |
| PDF → XML | 高保真 | `PdfToXmlConverter`：`<pdf><page><heading/paragraph/list/table/image>` 带 pt 坐标，与 PDF → HTML 共用 `page_semantic_blocks` 块判定；图片节点含原始像素宽高与 data URI | 结构可被 XSLT/脚本直接消费 |
| PDF → RTF | 尽力还原 | 优先 `pdf→docx` 后由 Word 另存 RTF（版式保真）；无套件时内置 RTF 1.9 写出器，仅保留文本并在头部标注 `degraded=text-only` | 有套件时版式随 Word；兜底路径文本完整 |
| PDF → 纯文本 | 高保真 | 逐页块级提取后按空间阅读顺序重排（双栏/乱序内容流），保留块内换行；外部对照见 `docs/COMPETITIVE_BENCHMARK.md` | 字符级召回 1.0000 |
| PDF → Excel | 高保真 | 线框/无框表格提取，扫描件无文本层页自动 OCR 重建表格，跨页合并、多表分 sheet；修复浅灰竖线交叉断口与合并区补空重复，成绩分布等横向合并区数值按行/列顺序还原 | 跨页表样本召回 0.9998；A3 扫描试卷分析样本双页解析为 2 张表（12×10 / 31×8） |
| PDF → PNG | 高保真 | 多页自动打包 ZIP | 页面级确定 |
| PDF → JPG | 高保真 | 质量 90 + 4:4:4 无色度抽样（避免彩边），多页 ZIP | 页面级确定 |
| PDF → JPEG 2000 | **无损** | `jp2_lossless=True` 默认无损，多页 ZIP | 页面级确定 |
| PDF → TIFF | 高保真 | 多页 TIFF（上限 50 页） | 页面级确定 |
| PDF → PowerPoint | 尽力还原 | 按源页尺寸建幻灯片（不拉伸 16:9），逐行可编辑文本框保留字号/颜色/字体族/粗斜体与坐标；图片与矢量图形擦除原文字后按页渲染为背景图（纯文字页不生成背景），扫描件走 OCR 回退 | 字体/颜色/位置与源页一致，图形层视觉保真 |

### 2.2 图片为源（106 条）

| 源 | 能力 | 还原度 |
|---|---|---|
| JPG / PNG / BMP / TIFF / WEBP / GIF / ICO / AVIF / HEIC（9 种两两互转 72 条） | → PNG / BMP / TIFF / ICO | **无损** |
| 同上 | → JPG / WEBP / GIF / AVIF / HEIC | 高保真（默认质量 90，GIF 256 色） |
| JPG / PNG / BMP / TIFF / WEBP / GIF / HEIC / AVIF | → PDF（8 条） | 高保真 |
| PSD（合并图） | → PNG / BMP / TIFF / ICO（4 条无损）；→ JPG / WEBP / GIF / AVIF / HEIC / PDF（6 条高保真） | 仅导出合成图，不解析图层 |
| RAW（相机 RAW，只读） | → PNG / JPG / BMP / TIFF / WEBP / GIF / ICO / AVIF / HEIC / PDF（10 条高保真，需可选 `rawpy`） | 全尺寸 sRGB 8-bit，相机白平衡+去马赛克；CR2/CR3/NEF/ARW/DNG 等扩展名归一为 `raw`，不写 RAW |
| JPG / PNG / BMP / TIFF / WEBP / HEIC | → Excel（表格截图 OCR 重建行列） | **尽力还原**（需清晰正对） |

图片互转额外支持：质量 1–100 / 目标体积压缩（JPG/WebP/AVIF/HEIC）、按最大宽高缩放、DPI 设置、旋转与翻转、
EXIF 方向自动摆正、透明保留/背景色拍平、RGB/RGBA/灰度/索引色/黑白二值（1-bit）、调色板颜色数与抖动、
JPG/AVIF 色度采样 4:4:4/4:2:2/4:2:0、TIFF none/LZW/ZIP/G4 压缩、16-bit PNG/TIFF、多页 TIFF、
GIF/WebP/AVIF/HEIC 动图保留或首帧、ICO 多尺寸（小于 16px 的合法小图按原尺寸写出）、ICC 保留/剥离/转换 sRGB·Display P3·Adobe RGB、
元数据清除/去 GPS/保留、场景预设（网页/电商/证件照/打印/扫描）。16-bit 仅 PNG/TIFF 生效；
ICC 仅对 JPG/PNG/WebP/TIFF/AVIF/HEIC 的 RGB/RGBA 输出生效；其余多帧目标保持 ZIP 输出。
AVIF 使用 Pillow 内置 libavif；HEIC 编码依赖 pillow-heif 的 x265 编码器（缺失时该方向标记不可用）；相机 RAW 依赖 rawpy/LibRaw（缺失时 RAW 方向标记不可用并提示安装）。

### 2.3 Office / 文本 / 数据为源（55 条）

| 源 | 能力 | 还原度 | 备注 |
|---|---|---|---|
| DOCX | → HTML / MD / TXT | 高保真 | 保留标题/列表/表格、粗斜体、外部超链接（仅 http/https/mailto 输出为链接，其他协议降级文本）与内嵌图片（自包含 data URI 按原位置输出） |
| DOCX | → PDF | 尽力还原 | 有 LibreOffice 或 WPS / Office 时高保真，否则内置渲染（标题/段落对齐/粗体/表格与递归嵌套表格/列表项目符号与编号/内嵌图片等比缩放/DrawingML-VML 文本框/页眉页脚/正文显式分页符） |
| DOCX | → PNG / JPG | 尽力还原 | 两段式：先排版成 PDF（Word COM 优先）再逐页渲染；**分页由套件决定**，多页打包 ZIP |
| DOCM/DOTX、XLSM/XLTX、PPTM/PPSX/POTX | 复用 DOCX/XLSX/PPTX 链路 | 随目标格式 | OOXML 宏、模板与放映包按同构容器读取；不执行宏，另存为无宏标准 `.docx/.xlsx/.pptx` 或用户选择的目标格式 |
| PPT / PPTX / XLS / XLSX | → PNG / JPG | 高保真 | 同上两段式，必须依赖 WPS / Microsoft Office / LibreOffice；缺套件时明确报错不产错版图 |
| DOC / PPT / PPTX / XLS / XLSX / RTF | → PDF | 高保真 | 依赖 LibreOffice 或 WPS / Microsoft Office（COM 导出，版式与原文一致） |
| ODT | → PDF | 尽力还原 | LibreOffice / 真 Microsoft Word COM 优先（WPS 打开 .odt 会挂起，已跳过），否则解析 content.xml 内置排版（标题/段落/列表/表格/包内 `draw:image` 图片） |
| ODS | → XLSX / CSV | 高保真 | 解析 content.xml：保留多工作表、数值/布尔/日期类型与合并单元格；CSV 单表格式导出第一张工作表 |
| ODP | → PPTX | 尽力还原 | 解析 content.xml 按源页尺寸（`fo:page-width/height`）建幻灯片，输出可编辑文本框与 paragraph/表格行，内嵌图片按 frame 坐标与尺寸写入；动画与复杂母版样式不做还原 |
| TXT / MD | → Word | 高保真 | Markdown 复用统一 AST：标题、列表、表格（表头加粗并跨页重复）、代码块、引用、分隔线、外部链接与行内/块级 OMML 公式；`.txt` 保持逐行字面量 |
| MD | → HTML | 高保真 | CommonMark/GFM：ATX/Setext 标题、嵌套列表（ul/ol 混排与起始页）、GFM 任务列表（☑/☐）、删除线、表格（单元格行内样式）、代码块、引用、链接/图片（含 title 与链接图）、尖括号/裸 URL 自动链接、硬换行、分隔线、行内公式；`javascript:` 等非安全链接与图片降级为文本，原始 HTML 标签转义 |
| MD / HTML / TXT | → PDF | 尽力还原 | 无 LibreOffice 时用 PyMuPDF Story 内置排版：MD 支持带边框与对齐的表格、代码块、引用、分隔线、数学块与本地图片；HTML 支持相对路径本地图片；TXT 按空行分段并保留换行；本地资源通过 Story archive 解析且不联网 |
| CSV / TSV / JSON / YAML / XML | → Excel / CSV / TSV / JSON / YAML | 高保真 | CSV 逗号分隔、TSV 制表符分隔；CSV/TSV → JSON 时首行为表头；JSON/YAML 支持对象数组、二维数组与键值对象表格化，YAML 使用 safe_load 拒绝任意对象标签；通用 XML → JSON/YAML 保留属性、命名空间与重复子元素 |
| XLSX | → CSV / TSV / JSON / PDF | 高保真 | CSV/TSV 为单表格式，只导出活动工作表；JSON 多表输出 `{表名: 二维数组}` |
| XLSX | → HTML | 高保真 | 合并单元格 rowspan/colspan、列宽行高、字体/填充/边框、数字格式与百分比；多 sheet 带导航 |
| XLSX | → XML | 高保真 | 默认 SpreadsheetML 2003（`<?mso-application progid="Excel.Sheet"?>`，Excel / WPS 双击可开，实测 Excel 打开还原表名/合并区/数值）；`CONVERT_SPREADSHEET_XML_MODE=structure` 输出带 `ref`/`rowspan`/`colspan`/`type` 的结构树 |
| MD | → JSON | 高保真 | AST 结构树：标题/段落/列表（嵌套深度与逐项有序标记）/代码/表格/公式/行内图片与链接 title，带源码行号，便于回溯与入库 |
| MD | → LaTeX | 高保真 | `.tex` 源文件：标题→`\section`、表格→`tabular+booktabs`、代码→`verbatim`、公式原样透传；中文自动用 `ctexart` |
| EML | → TXT / MD / HTML | 高保真 | 主题/收发件/正文 |
| EPUB | → TXT / MD / HTML | 高保真 | 按 spine 顺序，无 DRM；MD 保留标题/列表/强调/链接与包内图片（data URI）；HTML 合并章节并嵌入本地图片，去除 `<script>`、事件处理属性与 `javascript:`/`vbscript:` 链接 |
| CBZ | → PDF | 高保真 | 按文件名顺序合成 |

---

## 3. 文档操作能力清单（24 项）

| 操作 | 还原度 | 能力边界 |
|---|---|---|
| 页面管理 | 高保真 | 合并 / 删除 / 提取 / 重排 / 插空白页 / 清理空白页 / N-up 拼版（2/4/6/9 页）/ 海报打印（rows×cols 瓦片，可设重叠边）/ 扫描页自动纠偏（`deskew`，水平投影方差估计倾斜角，仅倾斜页栅格转正）/ 书签编辑（`1-3,5` 页码语法，书签用 `toc` JSON） |
| 混合合并 | 高保真 | Word / PPT / Excel / 图片 / PDF 按拖入顺序合成一份 PDF，每个来源一个一级书签；Office 来源强制走 WPS / Office / LibreOffice 真实排版，缺套件明确报错（不静默降级） |
| 混合合并 → 图片 | 高保真 | 与「混合合并」同一套规范化与页序，落盘改为逐页栅格化：每页一张 PNG（默认，无损）/ JPG，打包 ZIP；`dpi` 72–600（默认 150）、`quality` 30–100（默认 88，仅 JPG） |
| Word 真合并 | 高保真 | 多份 `.docx/.doc/.rtf/.odt` → 一份可编辑 `.docx`（OPC 级拼装，保留各自样式/图片，来源间分页）；`.doc/.rtf` 需 WPS / Office 先转 docx，`.odt` 直接解析 content.xml |
| PPT 真合并 | 高保真 | 多份 `.pptx/.ppt` → 一份可编辑 `.pptx`（PowerPoint `Slides.InsertFromFile`，各页沿用原设计）；缺 PowerPoint / WPS 演示时明确报错 |
| 多图合成一张 | 高保真 | 网格（默认按张数开方）/ 纵向长图 / 横向长图，可设列数、间距、底色、最大宽度；等比居中、不做裁剪 |
| 拆分 PDF | 高保真 | 逐页打包 ZIP |
| 旋转页面 | 高保真 | 90/180/270 |
| 按百分比裁剪 | 高保真 | 四边独立 |
| 添加页码 | 高保真 | 位置 + 起始页码 |
| 加水印 | 高保真 | 45° 斜向，支持中文 CJK |
| 多图合并 PDF | 高保真 | |
| 压缩与优化 | 高保真 | 基础/强力/PDF-A/扫描增强（Ghostscript，缺失时标不可用） |
| 加密 / 解锁 | 高保真 | AES-256，用户/权限双密码 |
| 清除内容 | 高保真 | 去水印 / 删文本 / 自动脱敏（底层真删除，非遮挡） |
| 填写 PDF 表单 | 高保真 | AcroForm 字段 |
| 编辑文字 | 高保真 | 查找替换，**仅近似等长文本** |
| 块级编辑 | 高保真 | 改字 / 删字 / 换图 / 贴图 / 签名图 / 批注与批注扁平化。第 1 个文件为 PDF，换图/贴图/签名图的第 2 个文件为图片素材；改字继承原字号与颜色，长文本可缩字号塞回原框；擦除保留表格框线与底纹（`graphics=LINE_ART_NONE`）；中文文本层带定位空格（「张 三」）走字形级匹配；批注支持高亮/下划线/删除线/便签/文本框/矩形/椭圆/直线，`flatten_annotations` 用 `Document.bake` 固化批注外观；`signature` 默认最后一页底部居中放第 2 个文件的签名图；`add_form_field`/`update_form_field` 支持新建与编辑文本框/复选框字段（`field_name` 定位，重复字段名拒绝） |
| 导出批注清单 | 高保真 | 导出批注为 JSON（页码 / xref / 类型 / 坐标 / 内容 / 作者 / 主题 / 透明度 / 颜色），支持 `pages` 页码表达式筛选 |
| 比较与评分 | 高保真 | 差异报告 / 质量评分（3-gram 召回 + 逐页渲染相似度） |
| 生成大纲目录 | 高保真 | 标题层级 + 页码 |
| 字段抽取 | 高保真 | 发票/合同/简历 → 稳定 JSON（含 `missing`/`coverage`） |
| 批量发票台账 | 高保真 | 多份发票 → Excel（数值金额 + SUM 合计） |
| 智能分类归档 | 高保真 | 发票/合同/简历 → 分类 ZIP + 清单 |

**未做**：涂改、数字签名（已决定不实施）、整段自动回流重排（等长替换与块级编辑已支持，见 §3 与 §5.3）。

---

## 4. OCR 与版面分析

| 能力 | 状态 | 还原度 |
|---|---|---|
| OCR 识别 | RapidOCR（默认）/ Tesseract（启动探测 `--list-langs`，缺失语言自动回退并提示）/ Windows OCR 三引擎自动回退；拍照件自动透视（梯形）矫正（`ocr/perspective.py`）与弯曲/书脊卷曲纵向矫正（`ocr/curvature.py`，投影追踪 + 列向 `remap`，直页/线性倾斜/少文本不动），两条链路均与原图识别结果择优；红章页、疑似水印重复文字、疑似相机水印、透视/弯曲矫正写入识别阶段提示 | **0% 字符错误率**（5 份逐字门禁：手写 ×2、红章、手机拍照、证件） |
| OCR 关键内容召回 | 锚点模式门禁 | 100%（4 份长文档/长图） |
| 扫描件 → 可编辑 Word / PPT / TXT / MD | 已实现 | 表格重建 + 置信度标注 |
| 版面分析（`POST /api/ocr/analyze`） | 已实现 | 逐页文字 + 坐标 + 置信度 |
| 公式识别 | LaTeX → OMML（`[formula]` extra，pix2tex） | 需人工校对 |

---

## 5. 已知差距（实测得出，按严重度排序）

### 5.1 PDF → Word 排版保真 —— 主指标已达标并冻结

目标文档第 4 节把「排版不跑」列为**不可让步**的底线，README 仍按转换质量标签标「尽力还原」。当前 36 份主基线与 111 份公开扩展版式均已超过 0.95 / 0.88 目标，剩余极端版面按 `docs/CONVERGENCE_LEDGER.md` 保守保留原版式/原图，不再逐样本追加启发式：

| 差距 | 影响 | 状态 |
|---|---|---|
| 公式不是 OMML 可编辑公式（`oMath`=0），是碎片化普通文本 | Word 里不能当公式编辑 | **已修（2026-12-20 更新）**：流式路径由 `restore_formulas` 启发式 + `restore_formulas_ocr`（pix2tex 行框 OCR）转 OMML；`restore_formulas` 对夹数学符号的英文/中文叙述段只切出行内公式片段（中文无空格时以汉字/全角标点为分词边界），正文保持普通文本；页数守护回退固定版式后，`restore_formulas_fixed_layout` 结合 DOCX 数学字体、源 PDF 数学字体签名与 run `w:position` 基线重建上下标，对安全纯公式行与正文行内数学片段转 OMML。当前默认转换 5 份 arXiv 数学论文 2534 行保留率 1.0、同分母保守可编辑率 **0.9057**、可评估公式对象 **0.9858**（独立公式 100.00%、行内 **0.9308**）；全量 18 份 3189 行保守可编辑率 **0.8812**、可评估可编辑率 **0.9687**；剩余同排重叠拆行公式碎片/跨文本框重组按收敛台账冻结 |
| 矢量图形被 OpenCV 轮廓检测切成碎片 | 电子发票场景最严重 | **已修**（整体栅格化，见 §5.2） |
| 合并单元格被展开、内容复制成整行重复 | 表格读起来重复 | **已修**（还原 `gridSpan`） |
| 椭圆监制章整体丢失 | 发票防伪标志缺失 | **已修**（整体栅格化保留） |
| 标题下装饰双线丢失 | 装饰性 | 按台账保守保留（pdf2docx 不导出孤立线条，不为装饰线改主链路） |
| 页边竖排小字丢失（如发票「下载次数：1」） | 非数据 | 按台账保守保留（pdf2docx 隐藏 SVG 区域文字） |
| 浮动图环绕文字、跨页表格断裂 | 版式错乱 | 部分修复：每页单图与相邻多图共享图注均可成组归位（支持多页）；真正图文环绕与跨页极端表头泛化按台账保守保留原版式 |

**根因**：`pdf2docx` 是通用库，不理解「合并单元格」「矢量图形组」「装饰线」这些语义；需要自研后处理逐类修补，成本高、样本依赖强。

### 5.2 已修复部分的实测数据

真实样本（`tests/测试文件/`，含个人信息，不入库）：

| 样本 | 覆盖点 | 修复前 | 修复后 |
|---|---|---|---|
| 电子发票 (6) | 矢量碎片 | 25 张碎片 | **5 张**（章完整保留） |
| 电子发票 (6) | 标题完整性 | 被拆成「子发票…」+ 飘字 | **完整单 run** |
| 电子发票 (6) | 表格重复列 | 整行重复 5 次 | **无重复**，`gridSpan` 还原 |
| 发票 (1)(7) | 碎片 | 8 张 | 3 张 |
| 论文样本 | 碎片 | 17 张 | 11 张 |
| 7 份真实样本 | 字符级召回 | — | **零变化**（0.9858–1.0000） |

### 5.3 编辑能力：已落地块级编辑，完整重排不做

目标：像 Word 那样直接改文字 / 替换图片。

现状：**已落地** `pdf_edit_text`（查找替换，近似等长文本）与 `pdf_edit_content`（块级改字 / 删字 / 换图 / 贴图 / 批注，保留原字号与颜色，擦除保留框线与底纹），见 §3 与 `docs/INDUSTRY_LEADER_GAP.md`。仍不做整段自动回流重排（早期评估判定 >16 周，成本过高）；需要重排时走「OCR → 可编辑 Word/PPT → 再转 PDF」的替代路径。

### 5.4 格式覆盖缺口

目标全景（`PROJECT_GOALS.md` §6.1）约 50+ 种格式，现状 33 种源格式（DOCM/XLSM/PPSX 等 OOXML 别名归一到对应主格式，不重复计数）。缺口分三类：

| 类别 | 缺口 | 成本 |
|---|---|---|
| **低成本可补** | TSV/XML/YAML/DOCM/XLSM/PPSX/ODS/ODP 已补齐；WPS 按不做口径 | 已收口 |
| **中等成本** | MoBI/AZW3/FB2/DJVU/CBR、PostScript 等 | 中（需新依赖与格式知识） |
| **明确不做** | DWG/DXF、XPS/OXPS、PS/EPS、MSG/PST/ICS、JPEG XL（JXL，GPL-3.0 阻塞）、CMYK 印刷链路、HDR、音视频 | 高（生态复杂、需求长尾；JXL/CMYK/HDR 已于 2026-12-16 按所有者决定 P2 收口不做；相机 RAW 已以可选 `raw` extra 落地，不在不做清单） |

（AVIF、HEIC 编解码与 PSD 合并图已于 2026-12-16 第四十一轮补齐，相机 RAW 只读解码于第四十二轮以可选 `raw` extra 补齐；PSD 仅导出合并图、RAW 仅只读；JXL/CMYK 印刷链路/HDR 已收口不做，无部分实现残留）

### 5.5 大文件性能

| 样本 | 路径 | 实测 |
|---|---|---|
| 911 页 / 111MB | → TXT | 2 秒 |
| 911 页 / 111MB | → MD | 68 秒 |
| 911 页 / 111MB | → **Word** | **403.21 秒 / 峰值约 2.9 GB / 156.9 MB**（2026-12-19 页数守护保守档；历史无守护 110 秒，flow 1642 页后回退固定 911 页）；分段 Office 计页 7 段合计 911 页 |
| 100 页文本层 | → Word（含页数守护） | **25.32 秒**（60 万字符级别公开样本 61/61/68 页折算 23.62/18.08/14.56 秒） |
| 54 页 / 37MB 图册 | → Word（直走固定版式） | **26.19–27.81 秒**（2026-12-18 同机，密集长文档直走固定版式 + 固定版式/公式还原复用一次 PDF 文本提取；优化前 63.73 秒→单次核验 57.22 秒） |
| 229 页 / 245MB 扫描 | → Word（OCR） | **约 16 分钟** |

**pdf2docx 自带的多进程无效，按页切片的多进程有效**（`multi_processing` 实测 819s vs 单进程 830s，仅 1.3%）。现改为按页切片 + `ProcessPoolExecutor` + zip 级合并，并叠加页数一致性守护、可用内存推导并发和 ≥800 页提前固定路由；仍保留「页数保护 + 耗时预估 + 建议替代路径」（`CONVERT_MAX_DOCX_PAGES` / `CONVERT_MAX_SCANNED_DOCX_PAGES`）。

### 5.6 其他

- **多栏扫描件 OCR 行序已接线**：`scanned_pdf.ordered_page_boxes` 复用 `reading_order.order_blocks`（所有非空行有 bbox 且 ≥4 行时按栏重排；排序后若左边缘回跳增加则保留引擎顺序，覆盖 4–5 栏报纸保护），`tests/test_ocr_reading_order.py` 覆盖；手写/极端倾斜仍有边界。
- **真实样本覆盖**：`eval_real_fidelity` 自动门禁仍覆盖 1 份文本层文档；公开语料清单已扩到 **111 份**并完成保真与双模式版式扩展基线（PDF 不入库），`tools/benchmark_gate.py` 校验清单、看板与 13 项核心阈值。
- 进度条已修复（长任务真实进度，`8af6ce8`）。

---

## 6. 优先级排序

排序依据：`价值（对目标三块投入的贡献） × 缺口严重度 ÷ 实现成本`。
成本口径：低 ≤ 2 周且有现成基础；中 2–6 周需引入新依赖；高 > 6 周需自研核心能力。

### P0 · 高价值 + 低成本（立即做）

| # | 事项 | 价值 | 成本 | 理由 |
|---|---|---|---|---|
| 1 | **打包版完整流程实测**（拖文件 → 转换 → 下载） | 高 | 低 | `tools/e2e_packaged.py` 与 CI `packaged-e2e` 已落地并每次构建校验；只剩发布前干净 Windows 人工验收 |
| 2 | ~~**补齐低成本格式**（TSV/ODS/ODP/XML/YAML/DOCM/XLSM/PPSX）~~ **已完成** | 中 | 低 | ODS → XLSX/CSV、ODP → PPTX 已注册；WPS 按不做口径 |
| 3 | ~~**真实样本门禁扩到全部文本层 PDF**~~ **已由公开 111 份扩展基线补强** | 高 | 低 | 公开语料清单 111 份、保真/版式扩展基线已落盘并纳入基准门禁校验；本地私有样本仍按隐私不入库 |
| 4 | ~~**PDF → Word 装饰线/竖排小字保留**~~ **按收敛台账保守保留** | 中 | 低 | 属于复杂版面长尾，默认页数守护/固定版式已保证内容与位置，不再逐样本硬补 |
| 5 | ~~**多栏扫描件 OCR 行序修复**~~ **已完成（2026-12-15）** | 高 | 低 | `scanned_pdf.ordered_page_boxes` 复用 `reading_order.order_blocks`，含 4–5 栏保护与 `test_ocr_reading_order.py` |
| 6 | ~~**大批量任务的内存/耗时优化**（分块流式 + 进度）~~ **已完成** | 中 | 中 | 100 页 25.32 秒达标；911 页守护保守档 403 秒/2.9 GB，分段计页与提前固定路由已落地 |

### P1 · 高价值 + 中成本（规划投入）

| # | 事项 | 价值 | 成本 | 理由 |
|---|---|---|---|---|
| 7 | **PDF → Word 浮动图环绕 / 跨页表还原** | **高** | 中 | 续页无重复表头已可自动回填并标记 `tblHeader`（仅高置信同列宽续表；支持单层与 2–5 层多级表头整组复制）；每页单图以及同页相邻多图共享图注的组合图已能按源坐标成组归位并支持多页；真正图文环绕仍需真实样本支撑 |
| 8 | **公式 → OMML（PDF 公式定位 + LaTeX 还原）** | 高 | 中高 | **已完成（2026-12-20 更新）**：流式路径由启发式 `restore_formulas` + `restore_formulas_ocr`（pix2tex 行框 OCR）转 OMML；固定版式路径由 `restore_formulas_fixed_layout` 回查源 PDF 数学字体签名并用 run `w:position` 基线重建上下标，对安全整行公式与行内数学片段转 OMML。当前默认转换 5 份数学论文 2534 行保留率 **1.0**、同分母保守可编辑率 **0.9057**、可评估公式对象 **0.9858**（独立公式 100.00%、行内 **0.9308**）；全量 18 份 3189 行保守 **0.8812**、可评估 **0.9687**；剩余同排重叠拆行公式碎片、跨文本框重组按收敛台账冻结，证据 `docs/baselines/formula_retention.json` |
| 9 | **PDF → PowerPoint 还原度提升** | 中 | 中 | **已增强（2026-12-21）**：按源页尺寸建幻灯片、逐行文本框保留字号/颜色/字体/粗斜体/坐标；图片与矢量图形擦除原文字后作为背景图保留（避免重影与整页截图）；扫描件仍走 OCR 可编辑 PPTX 回退 |
| 10 | **图片 → Excel 精度提升**（复杂表头 / 反光 / 小字） | 中 | 中 | 透视（梯形）矫正已接入（2026-12-18，斜拍拉正后再切行列），剩余缺口是复杂表头跨行跨列与反光/小字 |
| 11 | **Word 端合并单元格/浮动图锚点的原生保真** | 中 | 中 | 我们已还原 `gridSpan`，但 Word 浮动图锚点与页面边距的映射仍有偏差 |

### P2 · 高价值 + 高成本（战略投入，需立项）

| # | 事项 | 价值 | 成本 | 备注 |
|---|---|---|---|---|
| 12 | **PDF 原地编辑（完整重排）** | 中 | 高 | **部分完成**：等长替换与块级编辑（改字/删字/换图/贴图/批注）已落地；剩余整段自动回流重排不做，用「OCR/转 Word 再重排」替代 |
| 13 | **OFD 支持**（自研只读解析） | 中高 | 中高 | 库方案已验证不可行；**启动条件：≥3 份真实 OFD 样本** |
| 14 | **语义级文档比对**（条款级） | 中高 | 中高 | 现为逐行 diff，误报高 |
| 15 | **翻译保留版式** | 中 | 高 | 依赖 7/8 完成 |

### P3 · 不做（低价值 + 高成本）

排版编辑器（像素级）、CAD/音视频/专业长尾、通用 AI 聊天、云盘、移动原生 App、PDF 数字签名（法律效力）、PDF 翻译（已在 P2 评估）。

---

## 7. 建议的三个里程碑

| 里程碑 | 内容 | 周期 | 验收 |
|---|---|---|---|
| **M1 体验可信** | P0 的 1、3、5 + 干净环境人工验收 | 已完成主体 | `e2e_packaged` 与 111 份公开扩展基线已落地；剩余干净 Windows 人工验收 |
| **M2 版式达标** | P0 的 2、4 + P1 的 7、8 + 补齐浮动图/跨页表样本 | 已达成数值目标 | 36 主基线与 111 扩展版式均超过 0.95/0.88；复杂长尾按 `CONVERGENCE_LEDGER.md` 冻结 |
| **M3 能力扩张** | P1 的 9–11 + P2 的 13（视样本） | 按排期推进 | 格式覆盖 33+ 种源格式；OFD 仍需真实样本 |

---

## 8. 附录：数据采集方式

```powershell
# 能力矩阵（前端「能力中心」页的唯一数据源）
py -3.12 -c "from convert_tool.interfaces.http.container import Container; ..."

# 转换能力与质量标签
py -3.12 -c "from convert_tool.infrastructure.converters.factory import build_converter_registry; print(build_converter_registry().capabilities())"

# 文档操作
py -3.12 -c "from convert_tool.infrastructure.operations.factory import build_operation_registry; print(build_operation_registry().capabilities())"

# 真实样本保真门禁（PDF→Word）
py -3.12 -m tools.eval_real_fidelity

# OCR 精度门禁（9 份真实样本）
py -3.12 -m tools.eval_ocr_precision
```
