# 格式转换扩展方案（2026-12-15 澄清稿）

本篇回答三件事：**你提的每一条现在缺什么、怎么做、用什么口径验收**。
标「待定」的 4 项需要你拍板，其余已按"精度优先、离线本地"的既有原则定了默认方案。

---

## 一、验收口径（"业界第一"落到可测指标）

| 类型 | 指标 | 目标 | 现成工具 |
|---|---|---|---|
| 文本层类（html/xml/rtf/txt/md/latex/json） | 实义字符召回 | **100%**，不得丢字 | `tools/eval_fidelity_baseline.py` |
| 版面类（docx→png、xlsx→图片） | 行位置 / 严格对齐 | ≥0.94 / ≥0.88（沿用 fixed 基线） | `tools/eval_layout_iou.py` |
| 视觉类（渲染成图） | 与 Word 导出图 SSIM | ≥0.98（本机有 Office COM 时可测） | 新增 |
| 结构类（表格） | cell CER / 行列 F1 | ≤1% / ≥0.95 | `tools/eval_table_cer.py` |
| 合并类 | 页数守恒、书签层级、文本召回 | 页数 = Σ来源页；召回 100% | 新增 |

对标对象：Acrobat / WPS（PDF→Word/HTML/RTF）、pdf2htmlEX（PDF→HTML 保真度标杆）、
Docling（PDF→结构化 HTML/JSON）、Aspose（格式覆盖最全）。

---

## 二、转型需求逐条落地方案

### 2.1 Word → PNG（缺）

- **路径**：`docx → PDF`（Word/WPS COM 优先，无则内置排版降级）→ PyMuPDF 渲染 → PNG。
- **参数**：DPI 可选（默认 200，可到 300）；多页 → ZIP；可选"仅首页"。
- **质量**：有 Office 时与"Word 直接导出图片"一致；无 Office 时标注「降级渲染」。
- **工作量**：0.5 天（两条链都已存在，只加目标格式与探测）。
- 顺带补齐 `docx→jpg`、`pptx→png/jpg` 同一入口。

### 2.2 PDF → JPEG / JPEG2000 / RTF / HTML / XML

| 目标 | 方案 | 质量定位 | 工作量 |
|---|---|---|---|
| **JPEG** | 复用 `PdfToImageConverter` 增加 jpg 目标（`jpeg` 已是别名，注册 jpg 即自动可得） | 与 PNG 同源，质量参数 90 | 0.2 天 |
| **JPEG2000** | 同上，Pillow 已确认 `jpg_2000=True`；可无损或有损(rate) | 档案级 | 0.3 天 |
| **HTML（双模式）** | ①语义模式：复用 PDF 文本块、阅读顺序与表格提取 → HTML5 + `<table rowspan/colspan>`；②保真模式：绝对定位 div + 字体字号颜色 + 可选背景图，页尺寸走 `@page` | 语义=可编辑可检索；保真≈pdf2htmlEX | 3–4 天 |
| **RTF** | 首选 `pdf→docx`（现有最佳）→ Word/WPS COM 另存 `wdFormatRTF`；无套件时降级自写 RTF 1.9 写出器（fonttbl/colortbl、`\trowd` 表格、`\pngblip` 图片） | Word 打开无错、文本 100%、表格行列一致 | 2 天 |
| **XML** | **待定**，见决策点 1。默认按"通用结构 XML"实现，与语义 HTML 共用同一中间模型 | 结构完整、可 XSD 校验 | 2 天 |

### 2.3 图片 JPEG/PNG/JPG 互转（**已支持，无需开发**）

`png/jpg/bmp/tiff/webp` 两两互转共 20 个方向已注册，`jpeg` 是 `jpg` 的别名、`tif` 是 `tiff` 的别名，
HEIC 也能转出。所以这条只需要在文档/界面里写清"jpeg=jpg"，不计入开发量。

### 2.4 Excel → XML / HTML / 图片

| 目标 | 方案 | 工作量 |
|---|---|---|
| **HTML** | openpyxl 读样式：合并单元格、列宽行高、填充/边框/字体、数字格式、冻结窗格 → 内联 CSS 的 `<table>`；多 sheet 生成导航 | 1.5 天 |
| **XML** | **待定**，见决策点 1。默认 SpreadsheetML 2003（Excel 可直接打开） | 0.5 天 |
| **图片** | `xlsx → PDF`（Excel COM 按打印区域/分页）→ PNG；可选每 sheet 一图 | 1 天 |

### 2.5 Markdown → JSON / LaTeX

- **JSON**：AST 化输出（heading/paragraph/list/code/table/link/image/math/quote），带源码行号便于回溯；
  不用 HTML 转义，公式保留 `$...$` 原样。
- **LaTeX**：`.tex` 源文件——标题→`\section`、列表→`itemize/enumerate`、表格→`tabular`（可选 booktabs）、
  代码→`verbatim`、公式原样透传、中文按 `ctex` 文档类；转义 `_ & % # $ { } ~ ^ \`。
- 工作量：1.5 天。

---

## 三、文档操作（合并）

**统一底座**：任何来源 → 规范化 PDF 页 → 合并（`merge_pdfs` 已有书签偏移逻辑，直接复用）。

| 场景 | 默认输出 | 说明 |
|---|---|---|
| PDF + 照片混合 | **PDF** | 图片按 DPI 换算物理尺寸，保持原尺寸与方向（EXIF 摆正），可与 PDF 页任意交错 |
| Word + Word | **PDF**（可选 DOCX） | DOCX 真合并走现有 `docx_chunks` 的 OPC 级合并 + 分节符，保留段落/样式/编号 |
| PPT + PPT | **PDF**（可选 PPTX） | PPTX 真合并用 python-pptx 复制幻灯片，**母版差异会导致样式漂移**，需在界面明示 |
| Word + PDF + 图片 混合 | **PDF** | 按用户拖拽顺序落页，每来源一个书签 |
| 同上，要图片 | **ZIP（每页一张 PNG/JPG）** | 独立入口「混合合并 → 图片」（`merge_documents_images`），与 PDF 版同一套规范化与页序，`dpi` 默认 150 |

- 页码连续、书签按来源文件、可选生成目录页。
- 工作量：混合合并 + 统一入口 2 天；DOCX/PPTX 真合并各 1 天（可放 P2）。

---

## 四、"解析不对"缺陷（已定位到入口，非引擎）

> 历史记录：当时的「文档解析」入口及其前后端已于 2026-12-16 第三十六轮整体下线（可从 git 历史恢复）。需要可编辑文档请使用「格式转换」的 PDF → DOCX / HTML / XML 等能力。

实测：`利用正射影像立体像对的无人机测图系统.pdf` 用 CLI 转 DOCX，222 段、内容完全正确（正文即无人机测图论文）。

所以你看到「测试进度的跟踪方法、电子设备、计算机可读介质」+ 文件名 `xxx_解析.docx`，
指向 **Web「文档解析」页的缓存问题**：`web/app.js` 的 `state.understanding` 在切换/重新上传文件时
未清空，导出按钮直接用上一次结果（那个标题正是评审表里的专利名）。

**修法**（0.5 天）：解析结果绑定 `source_id`（文件名+大小+内容哈希），导出前校验与当前文件一致；
切换文件即清空；服务端回传 `request_id` 防串。补一条端到端用例（连转两份不同文件，第二份不得含第一份内容）。

> 需要你确认是从哪个入口拿到的（见决策点 4），我按实际入口修。

---

## 五、分批与排期

| 批次 | 内容 | 估时 | 状态 |
|---|---|---|---|
| **P0** | 解析缓存缺陷修复、PDF→JPEG/JPEG2000、Word→PNG（含 pptx→图片）、Excel→图片、图片互转文档说明 | 3 天 | ✅ 2026-12-15 完成（`1493b1c`） |
| **P1** | PDF→HTML（语义+保真双模式）、Excel→HTML、Markdown→JSON/LaTeX、混合合并（统一 PDF，另出「→ 图片」入口）、多图合成一张 | 8 天 | ✅ 2026-12-15 完成 |
| **P2** | PDF→RTF、PDF→XML、Excel→XML、DOCX/PPTX 真合并 | 6 天 | ✅ 2026-12-15 完成 |

每批完成即跑全量回归（当前 1335 passed / 2 skipped）、更新 `docs/CONVERSION_MATRIX.md` 与
`todolist.md`，并按老规矩 commit + push。

---

## 六、已确认的决策（2026-12-15）

| # | 问题 | 结论 |
|---|---|---|
| 1 | PDF→XML、Excel→XML 要哪种 XML？ | **通用结构 XML**（块类型/表格单元格/坐标）；另附 `docx→XML` 导出 WordprocessingML |
| 2 | Word→图片、PDF→RTF 是否允许依赖本机 Office/WPS？ | **允许**；缺失时降级并明确提示「未装 Office，版式可能有差异」 |
| 3 | 混合合并默认输出？ | **默认 PDF，同时支持输出图片**（每页 PNG，多页打 ZIP）；纯 Word / PPT 另提供"真合并"为 DOCX / PPTX |
| 4 | 「解析不对」的 DOCX 来自哪个入口？ | **Web「文档解析」页下载所得** → 当时按第四节修复了缓存串结果缺陷；该入口现已下线 |

> 图片作为合并输出时，页面尺寸沿用各来源原始尺寸（PDF 页按 pt、图片按 DPI 换算），
> 与 PDF 输出保持同一套页面模型，避免"合并成 PDF"和"合并成图片"版式不一致。

---

## 七、明确不做（避免无效投入）

- SVG/AVIF/CAD/OFD 输入、LaTeX→PDF、EPUB 生成：专用工具更合适，与"页"模型冲突。
- PDF→XML 的"PDF/UA 合规标签"（Tagged PDF）：属于无障碍合规，不是转换需求，成本极高。