<div align="center">

# 文档格式转换器

**本地运行 · 文件不上传云端 · 一套工具处理 202 项文档任务**

[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115+-009688.svg)](https://fastapi.tiangolo.com/)
[![Version](https://img.shields.io/badge/version-1.4.0-orange.svg)](pyproject.toml)
[![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey.svg)](#快速开始)

[功能特性](#功能特性) · [支持的格式](#支持的格式与能力) · [快速开始](#快速开始) · [使用方式](#使用方式) · [HTTP API](#http-api) · [配置](#配置) · [文档导航](#文档导航)

</div>

---

## 简介

**文档格式转换器**是一款面向日常办公与文档处理的本地工具：Python 后端 + 单页 Web 界面 + 命令行 + HTTP API。所有转换、OCR、公式识别和文档操作都在本机完成，**文件不上传云端，运行期可离线**。

项目按 DDD 分层组织，转换能力通过统一注册表暴露给 Web、CLI 和 API；每条能力都带保真度标签（`high` / `lossless` / `best_effort`）与可用性判断。

> 版本变更记录见 [CHANGELOG.md](CHANGELOG.md)，公开精度与性能汇总看板见 [docs/BENCHMARK.md](docs/BENCHMARK.md)，逐项证据见 [docs/baselines/README.md](docs/baselines/README.md)。

## 功能特性

- **本地优先、隐私安全**：默认绑定 `127.0.0.1`，本地转换 / OCR / 公式不需要任何外部 API key；上传与结果按 TTL 自动清理。
- **格式转换（177 条）**：覆盖图片、PDF、Office、OpenDocument、表格数据、文本、Markdown、HTML、邮件、EPUB、漫画归档等 **33 种源格式 → 24 种目标格式**；每条能力都有 `high` / `lossless` / `best_effort` 质量标签。
- **文档操作（24 项 / 7 类）**：合并、拆分、旋转、裁剪、页码、水印、压缩、加密、脱敏、表单、文字替换、块级编辑、批注、差异比较、大纲、字段抽取、发票台账与分类归档。
- **OCR 与版面分析**：扫描件转可搜索 PDF / TXT、版面分析、可插拔公式识别链；OCR 引擎按 **RapidOCR > Tesseract > Windows OCR** 自动选择，精度首选 RapidOCR；拍照件自动做**透视（梯形）与弯曲/书脊卷曲纵向矫正**，表格小字自适应放大并将坐标缩回原图，且与原图识别结果择优（红章、水印、相机水印、透视、弯曲均写入识别阶段提示）。扫描件表格遇到同列罗马数字序号漏识别一整行（如 II/III/IV/V 漏成 II/IV/V）时，按跳号与文本框纵向间距证据补回缺失行。
- **PDF → Word 页数与版面双守护**：支持「可编辑 / 保留原版式」两种落版方式；流式输出先核验页数，不一致自动回退固定版式（定位式可编辑文本），页数一致但行级版面严重错位时在默认自动模式下也保守回退；800 页以上超长文档在默认模式下直接走固定版式，避免先完成超大 flow 再回退；固定版式仍不一致或失败时整页原图落版，优先保证页数和原版式。
- **可编辑与版式兼顾**：固定版式保留文本框定位、字号和行距，并对文本框内的安全公式行转为可编辑 OMML（结合源 PDF 数学字体签名找回固定版式映射后丢失的公式身份，并按 run 基线 `w:position` 重建上下标结构）；固定版式正文里的行内数学片段也会在源 PDF 数学字体证据、括号/叙述词与重叠拆行防护通过后转成行内 `m:oMath`（拆行碎片按窄行宽度与横向重叠占比判定，正常行尾轻擦不误跳过）；流式正文里的行内数学片段只替换公式本身、周围英文叙述保持普通文本；跨页续表若续页缺表头会自动回填并标记重复表头（支持单层及 2–5 层多级表头，续页整组复制）；浮动图与图注按源页坐标成组归位（支持多页每页单图）；复杂跨页表头、合并单元格、页面纠偏、N-up 拼版、海报切瓦片等均有专项处理。
- **多种使用入口**：Web 界面、`convert-tool` 命令行、HTTP API 共用同一能力注册表，能力与可用性判断一致。
- **绿色免安装分发**：目标电脑无需 Python，复制 `dist/文档转换服务/` 目录或 zip 后双击 exe 即可使用。

## 支持的格式与能力

### 格式转换

| 类别 | 支持内容 |
|---|---|
| 图片与像素格式 | JPG / PNG / BMP / TIFF / WebP / GIF / ICO / AVIF / HEIC **九种栅格格式两两互转（72 个方向）**；PSD 合并图可导出 9 种栅格图与 PDF；相机 RAW（CR2/CR3/NEF/ARW/DNG 等，可选 `.[raw]` / rawpy）可导出 9 种栅格图与 PDF。支持质量与目标体积压缩、最大宽高与 DPI、透明底与背景色、RGB/RGBA/灰度/索引色/黑白二值、调色板颜色数与抖动、TIFF none/LZW/ZIP/G4 压缩、16-bit PNG/TIFF、多页 TIFF、GIF/WebP/AVIF/HEIC 动图保留或首帧、ICO 多尺寸、ICC 保留/剥离/转换 sRGB·Display P3·Adobe RGB、旋转翻转、元数据保留/去 GPS/清除与场景预设。 |
| 图片与其他 | 图片 → PDF、表格截图 → Excel、多图合成一张（网格 / 纵向长图 / 横向长图）。 |
| PDF 输出 | PDF → 图片（PNG / JPG / JPEG 2000 / TIFF）、文本、Markdown、HTML（语义或保真双模式）、XML（结构树）、RTF、Word、PPT、Excel。 |
| Office | Word / Excel / PPT → PNG / JPG（先排版 PDF 再逐页渲染）；Office / 文本 → PDF；Word → 文本 / Markdown / HTML；Excel → CSV / TSV / JSON / HTML / XML（SpreadsheetML 或结构树）。Office → PDF / 图片自动按 **WPS / Microsoft Office（COM 导出）→ LibreOffice → 内置排版兜底（仅 Word）** 选路，不依赖额外 Python 包。 |
| 表格与结构化数据 | CSV / TSV / JSON / YAML / XML / Excel 互通；YAML 可转 JSON / CSV / Excel，JSON 可转 YAML，通用 XML 可转 JSON / YAML；Excel → JSON 单表输出二维数组、多表输出 `{表名: 二维数组}`，Excel → CSV 只导出活动工作表。 |
| OOXML 宏文档 | DOCM / DOTX / XLSM / XLTX / PPTM / PPSX / POTX 按对应 OOXML 文档读取，并输出无宏标准格式（不执行宏）。 |
| OpenDocument 表格 / 演示 | ODS → XLSX / CSV（保留多工作表、数值/布尔/日期类型与合并单元格）；ODP → PPTX（按页转可编辑文本框，保留段落与表格文字，样式/动画/媒体尽力保留）。 |
| 文本与网页 | Markdown → HTML / 文本 / Word / PDF / JSON（AST）/ LaTeX；HTML → 文本；邮件（EML）→ 文本 / Markdown / HTML；EPUB → 文本 / Markdown / HTML（无 DRM）；CBZ 漫画 → PDF。 |
| 加密 PDF | 在「格式转换」页填写打开密码，本地解密后进入转换；密码不写入任务元数据。 |

> 说明：Office → PDF / 图片、Office 混合合并和 Word/PPT 真合并依赖本机办公套件。干净 Windows 请安装 **WPS、Microsoft Office 或 LibreOffice**；三者都未安装时相关能力标为不可用并提示安装。Word 转 PDF / 图片有内置兜底，但复杂版式仍建议安装真实 Office。**ODT → PDF** 例外：WPS COM 打开 `.odt` 会挂起，只有 LibreOffice 或真 Microsoft Word 走 COM，否则使用内置排版解析 `content.xml`。

### 文档操作（24 项 / 7 类）

- **页面与版面**：合并、拆分、旋转、裁剪、页码、插入空白页、清理空白页、N-up 2/4/6/9 页横向拼版、海报打印切瓦片（支持重叠边）、扫描页自动纠偏（`deskew`）、按 JSON 重建书签目录、大纲、压缩。
- **安全与表单**：加密、脱敏、新建/编辑表单字段、批注扁平化、签名图。
- **内容编辑**：**块级编辑**（`pdf_edit_content`）一套参数覆盖改字、删字、换图、贴图、签名图、批注与批注扁平化；改字继承原字号与颜色，长文本可自动缩字号塞回原框，擦除时保留表格框线与底纹。
- **批注与比较**：导出批注清单（JSON，含页码/类型/坐标/内容/作者/主题/透明度/颜色，可按页筛选）、差异比较。
- **数据抽取与归档**：字段抽取、发票台账、分类归档。
- **合并方式**：Word、PPT、Excel、图片与 PDF 混合合并为一份 PDF（每份一个书签），或按同一页序逐页导出 PNG/JPG ZIP；Word 真合并输出可编辑 `.docx`，PPT 真合并输出可编辑 `.pptx`。

### OCR 与版面分析

- 扫描件 → 可搜索 PDF / TXT、版面分析、阶段化 OCR 流水线。
- 表格单元格小图自动放大识别，低置信结果二次重试；低清扫描的浅灰框线会提高阈值重建并做严格网格校验，返回坐标统一映射回原始裁剪图，兼顾文字召回与行列定位。
- 公式识别支持启发式、OCR 兜底与可插拔识别器；公式候选结果标注「需人工校对」。
- 非 Windows 无内置 OCR，可安装 `.[ocr-rapid]`（跨平台、精度最佳，扫描件表格首选）或系统 Tesseract；Windows 可安装 `.[ocr-windows]` 使用内置 OCR。

完整能力列表见 [docs/CAPABILITY_INVENTORY.md](docs/CAPABILITY_INVENTORY.md) 与 [docs/CONVERSION_MATRIX.md](docs/CONVERSION_MATRIX.md)，实时可用性以 `GET /api/transformations` 为准。

## 快速开始

### 环境要求

| 项目 | 要求 |
|---|---|
| Python | 仅支持 **3.12**（`pyproject.toml` 声明 `>=3.12,<3.13`） |
| 硬件 | 最低 2 逻辑核 / 4 GB 内存 / 2 GB 可用磁盘；启用公式模型建议 8 GB 内存 |
| 并发 | 默认 `min(5, max(1, 核数 // 2))`，可用 `CONVERT_MAX_CONCURRENT_BATCHES` 覆盖（硬限 1–5） |
| 办公套件 | Office 高保真转换建议安装 WPS、Microsoft Office 或 LibreOffice；不装时程序提供相应的不可用提示 |
| 网络 | 首次安装依赖或下载模型需要网络；转换运行期可离线 |

### 方式一：绿色免安装版（目标电脑无需 Python）

在构建机执行一次：

```powershell
py -3.12 -m pip install -e .
py -3.12 -m pip install pyinstaller
py -3.12 build_server.py
```

产物在 `dist/文档转换服务/`：内置 Python 与已安装依赖，包含 `web/`、`storage/`、`使用说明.txt` 和启动/停止脚本。**只保留绿色免安装版**：将整个目录（或压缩为 zip）复制到目标电脑，双击 `文档转换服务.exe` 即可启动本地服务并打开浏览器；不需要安装，不写注册表，也不进入「卸载程序」。关闭控制台即停止，也可使用 `stop.bat`。

- 默认端口被占用时会自动顺延到 8000–8009，实际地址以控制台打印为准。
- 非 Windows 使用 `python3.12 build_server.py`，分发目录后运行 `start.sh` / `stop.sh`。
- `web/` 可单独替换前端资源，`storage/` 保存任务数据与 PID。
- 浏览器模式包**不包含公式模型**；默认不打包可选的 TableFormer 实验权重（约 215 MB，运行期默认关闭），设置 `CONVERT_INCLUDE_TABLEFORMER=1` 才会带入；默认保留 SLANet+ 表格模型与 RapidOCR，保持离线可用。
- 需要 OCR 时，构建机需提前安装 RapidOCR（`.[ocr-rapid]`，模型随包进入 `_internal/rapidocr_onnxruntime/`）、Tesseract 或 Windows OCR（`.[ocr-windows]`）。
- 相机 RAW 需要先在构建机安装 `.[raw]`（rawpy）再打包；**JXL、CMYK 印刷链路与 HDR 已明确不做**，不提供对应入口，也不引入相关依赖。
- 默认产物约 333 MB（已排除 TableFormer、scipy/pandas 与 cv2 视频 ffmpeg DLL）；体积裁剪不得删除默认启用的精度模型或算法；当前体积已确认收口，不再继续瘦身。
- 打 `v*` tag 推送后，GitHub Actions（`.github/workflows/release.yml`）会在 `windows-latest` 跑测试、打包并发布绿色版 zip 与 SHA256 校验和。

### 方式二：源码运行

```bash
# Windows：双击 run.bat（会自动选择 py -3.12 并校验环境），或手动执行：
py -3.12 -m pip install -e .
py -3.12 main.py

# Linux / macOS：
python3.12 -m pip install -e .
python3.12 main.py
```

按需安装可选依赖：

```bash
py -3.12 -m pip install -e ".[formula,ocr-rapid,ocr-windows,pdf2docx,heic,raw]"
```

开发测试使用 `.[dev]`；`requirements.lock` 仅为实测版本快照，不是安装入口。启动后浏览器会自动打开 `http://127.0.0.1:8000`（以控制台输出为准）。

**打开页面必须使用控制台打印的地址**，不要直接双击 `web/index.html`（`file://` 无法调用本地 API）。冷启动会先加载依赖并迁移数据库，页面显示「正在等待本地服务启动…」属正常现象。

<details>
<summary>Windows 防火墙与首次启动提示</summary>

Windows 首次运行会弹 UAC 申请入站放行：提权在后台线程进行，不会阻塞服务启动；最多等待 30 秒，未点击或点「否」不影响服务启动，控制台会打印以管理员身份补加规则的命令。若提示已有实例运行，先执行 `stop.bat` 再启动；端口全被占用时可用 `CONVERT_PORT` 指定其它端口。

</details>

### 可选依赖

| 安装 | 作用 | 缺失时 |
|---|---|---|
| `.[pdf2docx]` | PDF → Word | 该能力标「不可用」 |
| `.[heic]` | HEIC/HEIF 解码 | 相关能力标「不可用」 |
| `.[raw]` | 相机 RAW 解码（rawpy） | RAW 源格式标「不可用」 |
| `.[ocr-rapid]` | RapidOCR（ONNX 模型，跨平台，精度最佳，扫描件表格首选） | 回退 Tesseract / Windows OCR |
| `.[ocr-windows]` | Windows 内置 OCR | OCR 可能标「不可用」 |
| `.[formula]`（pix2tex） | 模型级公式识别 | 回退启发式 + 当前 OCR 引擎 |
| `.[table-structure]` | SLANet+ 表格结构识别 | 表格结构还原能力受限 |
| 系统 WPS / Microsoft Office / LibreOffice | Office（doc/odt/rtf/xls/xlsx/ppt/pptx）→ PDF 高保真 | 标「不可用」，提示安装任一套件或在 WPS / Office 里另存为 PDF |

## 使用方式

### Web 界面

启动服务后打开 `http://127.0.0.1:8000`。页面顶部三个页签支持 `?tab=convert|caps|ops` 直达：

- **格式转换**：多文件上传、目标格式选择、PDF→Word 流式/固定版式选择、加密 PDF 密码、高级像素导出选项。
- **文档操作**：24 项文档操作，按页面与版面、图片处理、压缩与归档、安全与表单、内容编辑、比较与分析、数据抽取分类展示。
- **能力说明**：查看全部能力的可用状态、保真度标签与不可用原因。

### 命令行

无需启动服务即可使用：

```powershell
convert-tool info                                   # 列出可用能力
convert-tool convert a.pdf --to md -o out           # 格式转换（可多文件）
convert-tool ops add_page_numbers a.pdf -p start=1  # 文档操作，-p KEY=VALUE
convert-tool batch a.pdf b.pdf --template rules.json -o out
```

退出码：`0` 成功 / `1` 执行失败 / `2` 参数或操作名错误。批量模板为 JSON 数组，示例见 [docs/DESIGN.md](docs/DESIGN.md)。CLI 与 Web 共用同一能力注册表。

### 安全与存储

- 默认绑定 `127.0.0.1` 免认证；设置非回环地址（如 `0.0.0.0`）时**必须**同时设置 `CONVERT_API_TOKEN`，否则启动失败。`/api/health`、`/api/metrics` 免鉴权。
- 本地转换 / OCR / 公式不需要任何外部 API key；`CONVERT_FORMULA_API_KEY` 仅在主动接入外部公式服务时才需要。
- 任务默认存储于 `storage/tasks.sqlite3`（`CONVERT_TASK_STORE=json` 可切回，首次自动迁移）；上传与结果按 TTL 清理，重启后任务不丢失。

## HTTP API

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查与任务计数 |
| GET | `/api/metrics` | Prometheus 指标（免鉴权） |
| GET | `/api/transformations` | 统一能力表，Web / CLI 的唯一数据源 |
| POST | `/api/conversions` | 多文件上传 + `target_format`；可选 `password` 解密加密 PDF；可选 `layout=flow\|fixed` 指定 PDF→Word 落版方式，后台执行；flow 默认优先保证输出页数与源 PDF 一致：先核验页数，不一致回退固定版式（定位式可编辑文本）；最终保真链后若页数一致但行位置/严格对齐过低，也会保守回退固定版式；仍不一致或失败则整页原图保留原格式；高密度单页多栏统计公报/指标解释类文档与 800 页以上超长教材在默认模式会直接采用定位式可编辑文本（显式 `layout=flow` 尊重用户选择；显式 flow 不做低版面质量回退） |
| GET | `/api/tasks` | 批量查询进度；支持 `?ids=a,b`、`limit`，返回 `X-Total-Count` |
| GET | `/api/tasks/{task_id}/result` | 下载单个结果 |
| POST | `/api/tasks/{task_id}/cancel` | 协作式取消 |
| POST | `/api/tasks/{task_id}/resume` | 断点续传 |
| POST | `/api/tasks/archive` | 打包下载（≤50 个 / 200 MB） |
| DELETE | `/api/tasks/{task_id}` | 删除单个任务 |
| DELETE | `/api/tasks` | 批量删除（`?ids=a,b`） |
| POST | `/api/operations` | 文档操作，直接返回结果 |
| POST | `/api/ocr/analyze` | 文本层与版面分析 |
| POST | `/api/ocr` | 扫描件 → 可搜索 PDF / TXT（同步） |
| POST | `/api/ocr/pipeline` | 阶段化 OCR 流水线 |

交互式文档：`/api/docs`。

## 配置

常用环境变量（完整列表、SSRF 与外部后端配置见 [docs/DESIGN.md](docs/DESIGN.md)）：

| 变量 | 默认 | 说明 |
|---|---|---|
| `CONVERT_HOST` / `CONVERT_PORT` | `127.0.0.1` / `8000` | 绑定地址 / 端口 |
| `CONVERT_API_TOKEN` | — | 非回环绑定必填 |
| `CONVERT_STORAGE_DIR` / `CONVERT_WEB_DIR` | 项目内 | 存储 / 前端外置目录 |
| `CONVERT_TASK_STORE` | `sqlite` | `sqlite` / `json` |
| `CONVERT_MAX_CONCURRENT_BATCHES` | 自动 | 并发上限 1–5 |
| `CONVERT_MAX_UPLOAD_MB` / `CONVERT_MAX_BATCH_MB` | `100` / `500` | 单文件 / 单批总上传限额 |
| `CONVERT_MAX_PDF_PAGES` | `200` | PDF→图片 / PDF→PPT 页数上限（超限提示先拆分） |
| `CONVERT_MAX_DOCX_PAGES` / `CONVERT_MAX_SCANNED_DOCX_PAGES` | `1500` / `500` | 转 Word 页数上限（超限提示预计耗时并建议改用 Markdown/纯文本） |
| `CONVERT_CHUNK_WORKERS` | 自动 | PDF→Word 分块并行度；按 CPU、物理内存总量与当前可用内存推导，上限 6（每进程约 0.85 GB、最多占总内存 40%，分块阶段另预留 1 GB）；Office 计页在分块进程池关闭后执行，内存紧张可设 `1` 单进程 |
| `CONVERT_CHUNK_PAGES` | 自动 | PDF→Word 单块页数；默认 10 页/块，重页自动改 5 页/块；>200 页整份文档按 100 页/块 |
| `CONVERT_PDF_FIXED_LAYOUT` | 关 | 设 `1` 时默认走「保留原版式」；前端选择优先于此开关 |
| `CONVERT_RESULT_TTL_HOURS` / `CONVERT_TASK_RETENTION_HOURS` | `24` / `72` | 结果 / 任务保留时间 |
| `CONVERT_LOG_LEVEL` / `CONVERT_LOG_FILE` / `CONVERT_LOG_KEEP` | `INFO` / `1` / `30` | 日志级别、文件开关与保留天数 |
| `CONVERT_OFFICE_COM` | `1` | 设 `0` 禁用 WPS/Office COM 导出，退回 LibreOffice 或内置排版 |
| `CONVERT_OFFICE_HOST` | `1` | 设 `0` 关闭常驻 PowerShell 宿主，退回一文件一进程 |
| `CONVERT_OFFICE_HOSTS` | `2` | 空闲宿主保留上限 1–8；WPS COM 本身串行 |
| `CONVERT_FIREWALL` | `1` | 设 `0` 跳过防火墙放行申请 |
| `CONVERT_OCR_WORKERS` | `1` | OCR 逐页并行度；单页推理已占满多核，通常保持 1 |

## 性能基线

单机实测（16 逻辑核 / 32 GB，本机装 WPS + Office，HTTP 层端到端，每项取 3 次中位数）：

| 场景 | 典型文件 | 耗时 |
|---|---|---:|
| PDF→TXT（文本层） | 60 页 / 2.5 MB | 0.13 s（约 460 页/秒） |
| PDF→PNG（zoom 1.6） | 60 页 / 2.5 MB | 3.0 s（约 20 页/秒，输出 14 MB） |
| PDF→Word（pdf2docx） | 25 页表格 | 6.2 s（约 0.25 秒/页） |
| PDF→Word（分块并行） | 100 页文本层 | 23.8 s（约 0.24 秒/页，6 进程，含页数守护核验） |
| PDF→Word（超大文档） | 911 页 / 111 MB | 旧 flow 基线 134 s / 180 MB；页数守护版本在内存紧张串行档曾测 403 s，flow 1642 页后固定回退；现已对 ≥800 页默认直接固定落版 |
| PDF→Word（图册型论文） | 54 页 / 35 MB（单页 4955 条矢量路径） | **26.19–27.81 s（≤30 s 达标）**；密集长文档直走固定版式 + PDF 文本提取复用（此前同机 63.73 s→单次核验 57.22 s） |
| 扫描件 OCR→TXT（1 页证件） | 2304×1920 | 3.2 s |
| 扫描件 OCR→TXT（4 页文档） | 55 行/页 | 12.5 s（约 3.1 秒/页） |
| DOCX→PDF（WPS/Office COM） | 1 页 | 3.1 s（首文件；之后每个约 1.6 s） |
| PPTX→PDF（39 MB 含大量图片） | 39 MB | 5.5 s |
| 5 个 DOCX 一次上传 | 5 × 1 页 | 8.1 s（关掉常驻宿主则 15.6 s） |

瓶颈主要集中在**扫描件 OCR**（单页推理约 2–4 秒，已通过进程内复用引擎从 5.0 秒降到 3.2 秒）与 **Office COM**（WPS COM 串行处理，常驻 PowerShell 宿主把每文件固定开销从 3.1 秒摊到 1.6 秒）。PDF→Word 使用按页切片、多进程与 zip 级合并，911 页从 830 秒降到 110–134 秒。页数守护后的新基线见 `docs/baselines/20261217_page_guard_fastcount_and_slim.md` 与 `docs/baselines/perf_20261217_page_guard.md`（可用 `py -3.12 -m tools.bench_perf` 复测）。

## 测试与质量

```bash
py -3.12 -m pip install -e .[dev]
py -3.12 -m pytest
py -3.12 -m ruff check convert_tool tests tools main.py build_server.py
py -3.12 -m ruff format --check convert_tool tests tools main.py build_server.py
py -3.12 -m mypy convert_tool
py -3.12 -m tools.benchmark_gate --check
py -3.12 -m tools.fetch_public_corpus --workers 6   # 下载 111 份公开基准样本到 tests/公开样本（不入库）
```

- Linux / macOS 将 `py -3.12` 换成 `python3.12`。
- 仓库自带 `.githooks/pre-commit`，克隆后执行一次 `git config core.hooksPath .githooks` 即可在提交时自动运行 lint / 格式 / 类型检查与公开基准门禁（看板同步 + 核心指标阈值 + 公开语料清单完整性）；本地补完样本后可追加 `--require-samples` 核对文件与 sha256。
- 公开语料清单在 `tools/public_corpus.json`（当前 111 份：政府报告/公报/白皮书/医疗与证件样证 17 份 + arXiv 开放获取论文 94 份），PDF 本体下载到 `tests/公开样本/` 且已 gitignore，不入库；`.github/workflows/ci.yml` 同样在每次提交运行基准门禁与完整测试。111 份扩展保真与双模式版式实跑结果见 `docs/baselines/public_corpus_111_baseline.*`、`public_corpus_111_layout_flow.*`、`public_corpus_111_layout_fixed.*`。
- 测试覆盖格式转换、文档操作、OCR、保真门禁、API 端到端与前端能力契约；受限沙箱下 ASGI / 真实 TCP 用例自动跳过，常规机器正常执行。
- 前端真实渲染测试 `tests/test_frontend_render.py` 需要 Chrome / Edge / Chromium，找不到时自动跳过；可用 `CONVERT_TEST_BROWSER` 指定浏览器路径。

测试设计与基线证据见 [docs/TEST_DESIGN.md](docs/TEST_DESIGN.md)、[docs/baselines/](docs/baselines/README.md)。

## 架构与扩展

```
convert_tool/
├── domain/          # 领域模型、值对象、枚举与端口
├── application/     # 用例编排：转换、任务、操作
├── infrastructure/  # 转换器、OCR、公式、保真修复、存储
└── interfaces/      # HTTP 路由、CLI、依赖注入容器
web/                 # 单页前端（HTML/CSS/JS）
tools/               # 评测、基准、语料与诊断脚本
tests/               # 单元、契约、端到端与保真门禁测试
```

依赖方向由外向内：`interfaces → application → domain`，领域层不依赖具体框架。PDF→Word 保真修复、页数守护、OCR 识别链、图像编码等实现细节见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) 与 [docs/DESIGN.md](docs/DESIGN.md)。

### 扩展一种新转换

1. 在 `convert_tool/infrastructure/converters/` 新增适配器，实现 `Converter.convert(context)`；
2. 在 `factory.py` 增加一行 `register(...)`，按需标注 `quality` 与 `available`；
3. 完成——领域 / 应用 / 接口 / 前端无需修改，前端会自动从 `/api/transformations` 读到新能力。

## 文档导航

| 文档 | 内容 |
|---|---|
| [docs/PROJECT_GOALS.md](docs/PROJECT_GOALS.md) | 项目目标与优先级 |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 分层架构、模块职责与端点映射 |
| [docs/DESIGN.md](docs/DESIGN.md) | 实现细节、环境变量参考与评测口径 |
| [docs/CAPABILITY_INVENTORY.md](docs/CAPABILITY_INVENTORY.md) | 能力清单、质量标签与已知边界 |
| [docs/CONVERSION_MATRIX.md](docs/CONVERSION_MATRIX.md) | 格式转换矩阵 |
| [docs/TEST_DESIGN.md](docs/TEST_DESIGN.md) | 测试策略与回归门禁 |
| [docs/FORMAT_EXPANSION_PLAN.md](docs/FORMAT_EXPANSION_PLAN.md) | 格式与像素能力扩展规划 |
| [docs/INDUSTRY_LEADER_GAP.md](docs/INDUSTRY_LEADER_GAP.md) | 与业界工具的能力差距 |
| [docs/CONVERGENCE_LEDGER.md](docs/CONVERGENCE_LEDGER.md) | 剩余问题收敛台账：达标冻结、保守保留、评测口径、架构 backlog 与明确不做项 |
| [docs/BENCHMARK.md](docs/BENCHMARK.md) | 由基线 JSON 自动生成的公开精度/性能看板与版本曲线（CI 校验一致；`--record` 追加历史快照） |
| [docs/baselines/README.md](docs/baselines/README.md) | 保真、性能与专项基线记录 |
| [todolist.md](todolist.md) | 迭代待办与历史记录 |

> 能力数量、测试数量等动态数字以 `GET /api/transformations` 与 `pytest` 实测为准；历史快照保留但不随代码更新，见 [docs/FEATURE_GAP.md](docs/FEATURE_GAP.md)、[docs/PRODUCT_ROADMAP.md](docs/PRODUCT_ROADMAP.md)、[docs/LAYOUT_FEASIBILITY.md](docs/LAYOUT_FEASIBILITY.md)、[docs/OFD_FEASIBILITY.md](docs/OFD_FEASIBILITY.md) 与 [docs/archive/](docs/archive/)。

## 已知边界

- **PDF→Word 是「尽力还原」**：扫描件、复杂表格公式不保证排版；公式候选一律标「需人工校对」，不代表模型保证。
- **页数与版面守护**：flow 模式转换后使用本机 WPS / Microsoft Office（COM `ComputeStatistics`，失败再渲染 PDF 数页）或 LibreOffice 核验页数；与源 PDF 不一致自动回退固定版式（定位式可编辑文本）。默认自动模式在最终保真链后还会把 DOCX 回导 PDF 做行级版面评分，前 40 页至少匹配 100 行且位置分 <0.80、严格对齐 <0.60 时回退固定版式；800 页以上超长文档默认提前走固定版式；显式选择 flow 时不做这些自动回退。固定版式仍不一致或解析失败则每页整页原图落版；三者均未安装时跳过核验并在日志提示安装。
- **固定版式公式**：仅在文本框内对安全整行公式与行内数学片段恢复 OMML；整行公式结合源 PDF 数学字体签名与 run 基线重建上下标；行内片段要求源 PDF 数学字体占比、括号平衡、无叙述/粘连连接词，支持绝对值/范数竖线、∥/⊤/≃/⪯/′/ˆ 等符号、`/(`/`[` 等含括号分母比值和 `cn`/`OP` 等短变量；`sRFr(UL)` 等含括号混合大小写标识符、`h, Q ≥1` 等逗号分隔前导变量链仅在固定版式源数学字体占比与片段校验通过时合并转换，并排除英文连接词/两字母停用词，拆行碎片仅在较窄行 ≤120pt 且横向重叠 ≥15% 时整组跳过；保留定位与行距，复杂碎片保留原文；中文正文无空格紧邻公式时以汉字/全角标点为分词边界，只把公式片段转为行内 OMML，中文叙述与数字区间不整句转公式。公式可编辑率评测区分「独立公式行」与「混排行内公式」（行内按源数学字体 span 与全部 OMML 并集覆盖率统计），并同时保留原分母保守指标；当前看板见 `docs/BENCHMARK.md`。
- **固定版式排版与字体**：逐行文本框段落显式关闭 `w:autoSpaceDE` / `w:autoSpaceDN`，避免 Word/LibreOffice 在数字与汉字边界自动补视觉空隙撑宽行；统计公报常用 `NEU-B3-Regular` / `NEU-HZ-Regular` 西文字体按 Times New Roman 映射以匹配源约 0.49em 的数字宽度；中文行凯体/宋体 run 内的 ASCII 括号、数字按真实字体文件度量补字距；字距补偿按 DOCX 实际写入的半磅取整字号估算自然宽，避免源 8.82pt 落成 9pt 后系统性多补正字距撑宽行；Times New Roman 度量改读本机真实字体文件（修正 `≥`/`≤`/`∞` 等符号在 base14 中退化成 1 em 的错量），LaTeX 可伸缩括号分段（U+2300–23FF）切 Cambria Math，单字符数学符号/`LMMath*` 字母按源 bbox 写 `w:w` 水平缩放；版面评测行位置/行宽按可见字形墨迹计算（去掉行首/行尾填充空格，不再把 PDF 导出丢失空白字符误判成错位）；固定版式逐行裁掉首尾填充空白并把文本框收缩到可见字形范围，行宽补偿不再把空白宽度摊到可见字符；公开 36 份/31 份可评估双基线为 flow **0.9800 / 0.9794**、fixed **0.9806 / 0.9813**（见 `docs/baselines/20261219_fixed_math_metrics.md`）。
- **票据型页面**（电子发票 / 行程单等）走独立的「按坐标重建」路径：框线、列宽、行高、字体、边框颜色、图片位置取自 PDF 原件，字符召回可达 1.000。
- **扫描件转文本**会提示先 OCR；非 Windows 无内置 OCR，需安装 RapidOCR 或 Tesseract；公式模型未随绿色版打包。
- **任务取消**为协作式，外部子进程只在任务边界生效。
- **明确不做**：JPEG XL（JXL）、CMYK 印刷链路、HDR；对应能力不提供入口，也不引入相关依赖。

## 许可

[MIT License](LICENSE) © 2026 小老鼠