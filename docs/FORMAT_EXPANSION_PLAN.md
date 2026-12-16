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

`png/jpg/bmp/tiff/webp/gif/ico/avif/heic` 两两互转共 72 个方向已注册（PSD 合并图为输入源另有 10 个方向），`jpeg` 是 `jpg` 的别名、`tif` 是 `tiff` 的别名。
所以这条只需要在文档/界面里写清"jpeg=jpg"，不计入开发量。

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

每批完成即跑全量回归（当前 1387 passed / 2 skipped）、更新 `docs/CONVERSION_MATRIX.md` 与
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

- SVG/CAD/OFD 输入、LaTeX→PDF、EPUB 生成：专用工具更合适，与"页"模型冲突。
- AVIF 输入的早期"不做"结论由 2026-12-16 追加目标取代：进入 P2 先评估包体/许可证（见第八节），但不阻塞当前主线。
- PDF→XML 的"PDF/UA 合规标签"（Tagged PDF）：属于无障碍合规，不是转换需求，成本极高。
- 图片像素扩展 P2 三项目 JXL、CMYK 印刷链路、HDR：2026-12-16 所有者明确收口不做；仓库未引入相关依赖、未注册能力、无部分实现残留。

---

## 八、追加目标（2026-12-16）：图片导出与像素格式转换

状态：**P0 已实施（2026-12-16，第三十九轮），P1 已实施（2026-12-16，第四十轮），P2 已收口（第四十一轮：AVIF/HEIC、PSD；第四十二轮：相机 RAW；JXL/CMYK/HDR 明确不做，见 §8.4）**；目标口径以 `docs/PROJECT_GOALS.md` §6.3 为准，本节只落技术方案与批次。
P0 落地：GIF/ICO 加入互转矩阵（7 格式 42 方向 + HEIC 7 方向）；新增 `ImageExportOptions`（任务持久化 + API 参数 + 高级像素格式面板），支持质量/目标体积、最大宽高、DPI、旋转翻转、背景色、RGB/RGBA/灰度/索引色、JPG 色度采样、元数据策略与场景预设。
P1 落地（第四十轮）：`color_mode=bilevel` 二值化、TIFF `none/lzw/zip/g4` 压缩、16-bit PNG/TIFF（自写 PNG/TIFF 16-bit 编码器；灰度保留真实 16-bit，RGB/RGBA 由 8-bit 提升；仅 PNG/TIFF 生效，其他目标自动降级 8-bit）、索引色调色板颜色数与抖动（`palette_colors` / `dither`）、多页 TIFF / 动图 GIF·WebP 保留或首帧（`frames`）、ICO 多尺寸（`ico_multi_size`）、ICC 保留/剥离/转换到 sRGB / Display P3 / Adobe RGB（内嵌 ICC v2 profile，仅 RGB/RGBA 输出到 JPG/PNG/WebP/TIFF 生效，灰度/二值/索引色跳过）。所有选项已接入 API Form、任务 JSON/SQLite 持久化与前端高级面板（资源版本 app 49 / style 49 / core 6）。

### 8.1 定位与分层

- 产品定位：**图片导出中心**——交互易用性参考美图类工具，能力完整性参考 Photoshop「导出为」、
  ImageMagick、FFmpeg、XnConvert。
- 两层 UI：
  - **普通模式**：目标格式、质量/目标体积、尺寸与 DPI、旋转翻转、透明背景、批量、场景预设。
  - **高级像素格式面板**：颜色模型、位深、通道与 Alpha、色度采样、有损无损/渐进式、
    ICC 策略、元数据策略、PNG/TIFF 编码选项。
- 术语：**文件格式转换**是容器/编码层；**像素格式转换（pixel format / `pix_fmt`）**是
  颜色模型、通道布局、位深、Alpha、色度采样层；**导出/色彩管理/重采样**是输出层；
  SVG/PDF→位图叫**光栅化（rasterization）**，不混称像素格式转换。

### 8.2 分批范围

| 批次 | 范围 | 验收口径 |
|---|---|---|
| **P0** | JPG/PNG/WebP/BMP/GIF/TIFF/ICO 互转；质量滑杆与目标体积压缩；透明保留/转白/自定义底色；尺寸、DPI、旋转翻转与 EXIF 自动摆正；元数据保留/清除（GPS 等）；RGB/RGBA/灰度/索引色、Alpha 增删/拍平、JPEG 等色度采样；批处理与场景预设（网页、电商主图、证件照、扫描归档、打印、截图/线条图） | 图种矩阵全方向可转；像素断言（尺寸/DPI/通道/位深/Alpha/色度采样）与元数据断言通过；默认不覆盖原文件；有损与元数据清除有显式提示 |
| **P1**（✅ 2026-12-16 第四十轮完成） | 黑白二值（1-bit）、TIFF CCITT Group 4 / LZW / ZIP、16-bit PNG/TIFF；调色板量化与抖动；多页 TIFF、ICO 多尺寸、动图保留/首帧；ICC 色彩管理与 sRGB/Display P3/Adobe RGB 转换；精确指定文件大小压缩（P0 已含 JPG/WebP 二分质量目标体积） | 压缩格式可被 Pillow/系统查看器回读；ICC 转换前后色值误差在阈值内；目标体积模式满足上限且不隐性降分辨率（除非用户允许） |
| **P2**（✅ 已收口：第一批第四十一轮 HEIC/AVIF/PSD + 第二批第四十二轮 RAW；JXL/CMYK/HDR 明确不做） | HEIC/AVIF 编解码；PSD 合并图、相机 RAW 只读解码；PDF→位图沿用现有「PDF→图片」能力 | 已落地项完成包体/许可证评估与样本门禁；JXL/CMYK/HDR 无对应实现与残留 |

### 8.3 硬约束

- 全部本地离线，沿用绿色免安装分发，新依赖必须做 Win x64 打包体积与许可证评估。
- 默认不覆盖原文件；有损转换、透明拍平、元数据剥离在界面明示；EXIF 方向先摆正再剥离。
- 自动抠图/人像美颜不纳入本模块；RAW/浮点通道/通道序等开发者向 raw pixel 导出不进消费级主界面。

### 8.4 P2 评估与落地结果（2026-12-16 第四十一/四十二轮）

| 能力 | 评估（包体 / 许可证 / 依赖） | 结论与落地 |
|---|---|---|
| **AVIF 编解码** | 环境 Pillow 13.0.0 原生带 libavif 1.4.2（`PIL.features.check("avif") == True`），零新增包；`pillow-avif-plugin` 1.6.0 cp312 wheel 7.4 MB / 解包 16.1 MB 已无必要；Pillow 原生支持 quality/speed/subsampling/icc/exif/动图 | ✅ 已实施：9 种栅格格式互转纳入 AVIF，退出 PDF，支持质量/目标体积/透明/ICC/EXIF/动图/色度采样；`pyproject` 要求 Pillow >= 11.3（AVIF 原生支持起点） |
| **HEIC 编码** | 已有可选依赖 `pillow-heif` 1.8.1（libheif + x265 4.3 编码器，`libheif_info().encoders` 含 x265）；绿色版 spec 已 `collect_all("pillow-heif")`，不新增包体，x265 为 GPLv2+ 但通过 pillow-heif 动态库分发已有 | ✅ 已实施：HEIC 从仅输入扩展为 9 种栅格格式互转 + PDF；`heic_encode` 探针在缺少 x265 时把写出方向标为不可用并给原因；HEIC 入向保持兼容 |
| **PSD 合并图** | Pillow 原生 `PsdImagePlugin` 读取 image data 合成图，零新增依赖；只读合并图，不解析图层，`PSB` 不支持 | ✅ 已实施：PSD → PNG/BMP/TIFF/ICO（无损）+ JPG/WEBP/GIF/AVIF/HEIC/PDF（高保真）；`PillowImageConverter` 与 `ImageToPdfConverter` 对 PSD 均单帧处理，避开 `ImageSequence` seek 图层 |
| **JPEG XL** | `pillow-jxl-plugin` 1.3.8 cp312 wheel 4.9 MB / 解包 12.7 MB；插件与 libjxl 打包为 **GPL-3.0-or-later**，与本项目 MIT 再分发不兼容；需额外原生 DLL | ⛔ 不做（2026-12-16 P2 收口）：许可证阻塞；仓库未引入插件、无 JXL 能力注册/前端入口或部分代码 |
| **相机 RAW** | `rawpy` 0.28.0 cp312 wheel 0.9 MB / 解包 2.5 MB，wrapper MIT + LibRaw LGPL-2.1；需真实 RAW 样本与后处理（白平衡/去马赛克）品质门禁 | ✅ 第二批已实施（可选 `raw` extra，默认绿色版不装也不纳入包体；装了 rawpy 打包时 `server.spec` 自动 `collect_all("rawpy")`）：CR2/CR3/NEF/ARW/DNG/ORF/RW2/RAF/PEF/SRW/X3F 等扩展名归一为 `raw`，只读解码为全尺寸 sRGB 8-bit（`use_camera_wb=True` + 全尺寸去马赛克），→ PNG/JPG/BMP/TIFF/WEBP/GIF/ICO/AVIF/HEIC/PDF 共 10 条（高保真）；缺 rawpy 时能力标不可用并给出安装提示。已用公开样本 kodak_dc50.kdc / iss030e122639.NEF 验证，PNG 与 rawpy 直出逐字节一致。使用/再分发须遵守 LibRaw LGPL-2.1（见 `打包.md`） |
| **CMYK 印刷链路** | 系统 `C:\Windows\System32\spool\drivers\color` 的 ICC 不可随绿色版分发；ECI/Adobe CMYK profile 再分发条款受限；Pillow 的 `convert("CMYK")` 只是无色彩管理的粗略分离，易误导印刷用户 | ⛔ 不做（2026-12-16 P2 收口）：精度优先，不接受假 CMYK；无可再分发 ICC 与 CMYK 输出链路，仅保留参数校验拒绝 `color_mode=cmyk` |
| **HDR** | Pillow 无 EXR/HDR 写入插件；32-bit float TIFF 需自写浮点编码器与色调映射策略；当前 16-bit PNG/TIFF 已覆盖高动态范围静态图的一部分 | ⛔ 不做（2026-12-16 P2 收口）：无 EXR/Radiance/浮点 TIFF 编解码、tone mapping 实现或能力注册；保留现有 16-bit PNG/TIFF |

P2 第一批实施后能力计数变化：转换 **120 → 154**（+34）、总计 **144 → 178**、源格式 **25 → 27**（+AVIF/PSD）、目标格式 **20 → 22**（+AVIF/HEIC）；还原度 `high 100 / lossless 37 / best_effort 17`。图片为源 62 → 96 条。
P2 第二批（相机 RAW）实施后：转换 **154 → 164**（+10）、总计 **178 → 188**、源格式 **27 → 28**（+RAW）、目标格式保持 **22**；还原度 `high 110 / lossless 37 / best_effort 17`。图片为源 96 → 106 条。

P2 收口确认（2026-12-16）：JXL、CMYK 印刷链路、HDR 均未实施，仓库无相关依赖、能力注册、前端入口或部分实现残留；P2 不再保留待评估项。