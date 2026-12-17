# 文档格式转换器

本地运行的文档格式转换工具：Python 后端 + 单页 Web 界面，**文件不上传云端**。架构按 DDD 分层，依赖方向由外向内。

> **文档索引**（按用途，冲突时以代码和本文件为准）：目标与优先级 [PROJECT_GOALS.md](docs/PROJECT_GOALS.md)；架构 [ARCHITECTURE.md](docs/ARCHITECTURE.md)；实现细节与评测基线 [DESIGN.md](docs/DESIGN.md)；能力现状 [CAPABILITY_INVENTORY.md](docs/CAPABILITY_INVENTORY.md) / [CONVERSION_MATRIX.md](docs/CONVERSION_MATRIX.md)；测试设计 [TEST_DESIGN.md](docs/TEST_DESIGN.md)；待办 [todolist.md](todolist.md)。
>
> 历史快照（保留但**不随代码更新**）：[FEATURE_GAP.md](docs/FEATURE_GAP.md)、[PRODUCT_ROADMAP.md](docs/PRODUCT_ROADMAP.md)、[LAYOUT_FEASIBILITY.md](docs/LAYOUT_FEASIBILITY.md)、[OFD_FEASIBILITY.md](docs/OFD_FEASIBILITY.md)、[archive/](docs/archive/)。能力数量、测试数量等会变的数字一律以 `GET /api/transformations` 与 `py -3.12 -m pytest` 实测为准。

## 快速开始

**目标电脑无需 Python**：在构建机执行一次 `py -3.12 build_server.py`，把 `dist/文档转换服务/` 整个目录复制过去，双击 `文档转换服务.exe` 即启动本地服务并打开浏览器。详见「打包分发（目标电脑免 Python）」。

源码运行**仅支持 Python 3.12**（`pyproject.toml` 声明 `>=3.12,<3.13`）。最低配置：2 逻辑核 / 4 GB 内存（启用公式模型建议 8 GB）/ 2 GB 可用磁盘。并发按 CPU 自动推导 `min(5, max(1, 核数//2))`，可用 `CONVERT_MAX_CONCURRENT_BATCHES` 覆盖（硬限 1–5）。

```bash
run.bat                                            # Windows 双击，自动选 py -3.12 并校验
py -3.12 -m pip install -e . && py -3.12 main.py    # Windows 手动
python3.12 -m pip install -e . && python3.12 main.py  # Linux / macOS
```

按需追加 extra：`pip install -e .[formula,ocr-rapid,ocr-windows,pdf2docx,heic]`（OCR 引擎优先级：RapidOCR > Tesseract > Windows OCR，精度首选 `ocr-rapid`）；开发测试用 `.[dev]`。`requirements.lock` 仅为实测版本快照，不作安装入口。浏览器自动打开 `http://127.0.0.1:8000`。

**安全**：默认绑定 `127.0.0.1` 免认证；设非回环地址（如 `0.0.0.0`）**必须**同时设 `CONVERT_API_TOKEN`，否则启动失败。`/api/health`、`/api/metrics` 免鉴权。本地转换 / OCR / 公式**都不需要任何外部 API key**；`CONVERT_FORMULA_API_KEY` 仅在主动接外部公式服务时才需要。

**存储**：任务默认 `storage/tasks.sqlite3`（`CONVERT_TASK_STORE=json` 可切回，首次自动迁移）；上传与结果按 TTL 清理，重启后任务不丢失。

### 打包分发（目标电脑免 Python）

```powershell
py -3.12 -m pip install -e . && py -3.12 -m pip install pyinstaller
py -3.12 build_server.py
```

产物在 `dist/文档转换服务/`：内置 Python 与构建机上已安装的依赖，包含 `web/`、`storage/`、`使用说明.txt` 和启动 / 停止脚本。**只保留绿色免安装版**：分发整个目录（或压缩成 zip），双击 `文档转换服务.exe`（或运行 `start.bat`）即启动服务并打开浏览器，不需要安装、不写注册表、不进入「卸载程序」；控制台关闭即停止，也可用 `stop.bat`。默认端口占用时顺延到 8000–8009，实际地址以控制台打印为准。`web/` 可单独替换前端资源，`storage/` 保存任务数据与 PID。

非 Windows 用 `python3.12 build_server.py`，分发目录后运行 `start.sh` / `stop.sh`。浏览器模式包不包含公式模型；需要 OCR 时构建机需先装好 RapidOCR（`.[ocr-rapid]`，模型会随包打进 `_internal/rapidocr_onnxruntime/`）、Tesseract 或 Windows OCR（`.[ocr-windows]`）。Office → PDF/图片、Office 混合合并和 Word/PPT 真合并依赖本机办公套件：干净 Windows 请安装 **WPS、Microsoft Office 或 LibreOffice**，程序会自动优先走 WPS/Office COM，其次 LibreOffice；未安装时相关能力会标为不可用并提示安装，Word 转 PDF/图片虽有内置兜底，但复杂版式仍建议安装真实 Office。按需追加的 Python 依赖需在**构建前**安装，否则对应能力在包内标为不可用（例如相机 RAW 需先装 `.[raw]` 再打包；JXL、CMYK 印刷链路与 HDR 已明确不做，不引入相关依赖）。打 tag `v*` 推送后，GitHub Actions（`.github/workflows/release.yml`）会在 windows-latest 跑测试、打包并发布绿色版 zip 与校验和。

页面顶部三个页签（格式转换 / 文档操作 / 能力说明）支持 `?tab=convert|caps|ops` 直达，便于收藏与分享指定页签。

**打开页面必须用控制台打印的 `http://localhost:端口/` 地址**，不要直接双击 `web/index.html`：`file://` 协议无法调用本地 API。冷启动需加载依赖与迁移数据库，页面会先显示「正在等待本地服务启动…」并在服务就绪后自动加载，属正常现象。浏览器在 `/api/health` 返回 200 后才自动打开；若本机代理或防火墙拦截健康检查，会再用 TCP 端口探测复核：端口未监听时只在控制台打印诊断、不打开错误页；端口已监听但回环超时（防火墙丢包）时仍打开浏览器，并提示按控制台给出的命令放行本程序。Windows 首次运行会弹 UAC 申请入站放行：**提权在后台线程进行，不会挡住服务启动**（UAC 不点也能先起来，最坏情况是浏览器连不上）；最多等 30 秒，没点或点「否」不影响服务启动，控制台会打印以管理员身份补加规则的命令，放行后重启本程序即可。若提示已有实例运行，先执行 `stop.bat` 再启动；端口全被占用时可用 `CONVERT_PORT` 指定其它端口。

### 可选依赖

| 安装 | 作用 | 缺失时 |
|---|---|---|
| `.[pdf2docx]` | PDF → Word | 标「不可用」 |
| `.[heic]` | HEIC/HEIF 解码 | 相关能力标「不可用」 |
| `.[ocr-rapid]` | RapidOCR（ONNX 模型，跨平台，精度最佳，扫描件表格首选） | 回退 Tesseract / Windows OCR |
| `.[ocr-windows]` | Windows 内置 OCR | OCR 标「不可用」 |
| `.[formula]`（pix2tex） | 模型级公式识别 | 回退启发式 + 当前 OCR 引擎 |
| 系统 LibreOffice / WPS / Microsoft Office | Office（doc/odt/rtf/xls/xlsx/ppt/pptx）→ PDF 高保真 | 标「不可用」，提示装任一套件或在 WPS / Office 里另存为 PDF；`docx / odt / html / txt / md → pdf` 有内置渲染兜底 |

## 能力概览

- **格式转换（174 条）**：图片互转（JPG / PNG / BMP / TIFF / WebP / GIF / ICO / AVIF / HEIC 九种格式 72 个方向，PSD 合并图可导出 9 种栅格图与 PDF，相机 RAW（CR2/CR3/NEF/ARW/DNG 等，可选 rawpy）可导出 9 种栅格图与 PDF；含质量/目标体积、尺寸/DPI、透明底与底色、RGB/RGBA/灰度/索引色/黑白二值、调色板颜色数与抖动、TIFF none/LZW/ZIP/G4 压缩、16-bit PNG/TIFF、多页 TIFF、GIF/WebP/AVIF/HEIC 动图保留或首帧、ICO 多尺寸、ICC 保留/剥离/转换 sRGB·Display P3·Adobe RGB、旋转翻转、元数据保留/去 GPS/清除与场景预设）/ 图片→PDF / 表格截图→Excel；PDF→图片（PNG / JPG / JPEG 2000 / TIFF）/ 文本 / Markdown / **HTML（语义或保真双模式）** / **XML（结构树）** / **RTF** / Word / PPT / Excel；Word、Excel、PPT → PNG / JPG（先排版 PDF 再逐页渲染）；Office / 文本→PDF；Word→文本 / MD / HTML；Excel→CSV / TSV / JSON / **HTML** / **XML（SpreadsheetML 或结构树）**；CSV / TSV / JSON / YAML / XML / Excel 互通（YAML 可转 JSON/CSV/Excel，JSON 可转 YAML，通用 XML 可转 JSON/YAML）；DOCM/DOTX/XLSM/XLTX/PPTM/PPSX/POTX 按对应 OOXML 文档读取并输出无宏标准格式；Markdown→HTML / 文本 / Word / PDF / **JSON(AST)** / **LaTeX**；HTML→文本；邮件（EML）→ 文本 / Markdown / HTML；EPUB → 文本 / Markdown / HTML（无 DRM）；CBZ 漫画 → PDF。每条带保真度标签（高保真 / 无损 / 尽力还原），「能力说明」页可查看可用状态与原因。Office → PDF / 图片按「本机 WPS / Microsoft Office（COM 导出，版式与原文一致）→ LibreOffice → 内置排版兜底（仅 Word）」的顺序自动选路，不需要额外装 Python 依赖；一条可用路径都没探测到时能力标为不可用并提示装套件（Excel / PPT 转图片无内置兜底，会明确报错）。**ODT → PDF** 例外：WPS 的 COM 打开 `.odt` 会挂起，所以只有 LibreOffice 或真 Microsoft Word 才走 COM，否则解析 `content.xml` 用内置排版（不装套件也能转）。Excel → JSON 单表输出二维数组、多表输出 `{表名: 二维数组}`；Excel → CSV 是单表格式，只导出活动工作表。
- **文档操作（24 项 / 7 类）**：合并 / 拆分 / 旋转 / 裁剪 / 页码 / 水印 / 压缩 / 加密 / 脱敏 / 表单填写 / 文字替换 / 块级编辑 / 批注清单导出 / 差异比较 / 大纲 / 字段抽取 / 发票台账 / 分类归档；分类为页面与版面、图片处理、压缩与归档、安全与表单、内容编辑、比较与分析、数据抽取。**块级编辑**（`pdf_edit_content`）一套参数覆盖改字、删字、换图、贴图、签名图、批注与批注扁平化：改字继承原字号与颜色，长文本可自动缩字号塞回原框，擦除时保留表格框线与底纹；批注支持高亮/下划线/删除线/便签/文本框及矩形/椭圆/直线图形批注，`flatten_annotations` 把批注烧进页面内容；`signature` 默认把第 2 个文件（签名图）放到最后一页底部居中；`add_form_field` / `update_form_field` 可新建与编辑文本框/复选框表单字段（按 `field_name` 定位，重复字段名拒绝）。**批注清单导出**（`pdf_annotations`）把批注导出为 JSON（页码/类型/坐标/内容/作者/主题/透明度/颜色），支持按页码范围筛选。**混合合并**支持 Word、PPT、Excel、图片与 PDF 按顺序并成一份 PDF（每份一个书签），也可以选「混合合并 → 图片」按同一页序逐页导出 PNG/JPG 打包 ZIP；**多图合成一张**支持网格、纵向长图、横向长图；**Word 真合并**输出可编辑 .docx、**PPT 真合并**输出可编辑 .pptx（与混合合并的拍平 PDF 互补）。**页面管理**（`manage_pages`）除合并/删除/提取/重排外，还支持在指定页后插入空白页（`insert_blank` + `count`）、清理空白页（`remove_blank`）、N-up 2/4/6/9 页横向拼版（`nup` + `per_sheet`，保留矢量与可选中文字）、海报打印按 rows×cols 切瓦片（`poster`，可设 `overlap_mm` 重叠边）、扫描页自动纠偏（`deskew`，仅倾斜页栅格转正，留空页码=全部页）以及按 JSON 重建书签/目录（`toc`）。
- **OCR 与版面分析**：扫描件→可搜索 PDF / TXT、版面分析、公式识别（可插拔链，候选需人工校对）。

实现文件映射与端点细节见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

## 命令行（无需启动服务）

```powershell
convert-tool info                                   # 列出可用能力
convert-tool convert a.pdf --to md -o out           # 格式转换（可多文件）
convert-tool ops add_page_numbers a.pdf -p start=1  # 文档操作，-p KEY=VALUE
convert-tool batch a.pdf b.pdf --template rules.json -o out
```

退出码 `0` 成功 / `1` 执行失败 / `2` 参数或操作名错误。批量模板为 JSON 数组（示例见 [docs/DESIGN.md](docs/DESIGN.md)）。CLI 与 Web 共用同一能力注册表，可用性判断一致。

## HTTP 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查与任务计数 |
| GET | `/api/metrics` | Prometheus 指标（免鉴权） |
| GET | `/api/transformations` | 统一能力表，前端唯一数据源 |
| POST | `/api/conversions` | 多文件上传 + `target_format`；可选 `password` 解密加密 PDF；可选 `layout=flow\|fixed` 指定 PDF→Word 落版方式（前端"可编辑 / 保留原版式"二选一），后台执行；**flow 默认优先保证输出页数与源 PDF 一致：页数不一致自动回退固定版式（定位式可编辑文本），固定版式仍不一致或解析失败则整页原图保留原格式**；高密度单页多栏统计公报/指标解释类文档在 flow/默认模式也自动回退为定位式可编辑文本，避免左右栏混排与页数膨胀 |
| GET | `/api/tasks` | 批量查询进度；支持 `?ids=a,b`，`limit` 只取最近 N 条并回 `X-Total-Count` |
| GET | `/api/tasks/{task_id}/result` | 下载单个结果 |
| POST | `/api/tasks/{task_id}/cancel` | 协作式取消 |
| POST | `/api/tasks/{task_id}/resume` | 断点续传 |
| POST | `/api/tasks/archive` | 打包下载（≤50 个 / 200 MB） |
| DELETE | `/api/tasks/{task_id}` | 删除单个任务 |
| DELETE | `/api/tasks` | 批量删除（`?ids=a,b`） |
| POST | `/api/operations` | 文档操作，直接返回结果 |
| POST | `/api/ocr/analyze` | 文本层与版面分析 |
| POST | `/api/ocr` | 扫描件→可搜索 PDF / TXT（同步） |
| POST | `/api/ocr/pipeline` | 阶段化 OCR 流水线 |

交互式文档：`/api/docs`。

## 常用配置

| 变量 | 默认 | 说明 |
|---|---|---|
| `CONVERT_HOST` / `CONVERT_PORT` | `127.0.0.1` / `8000` | 绑定地址 / 端口 |
| `CONVERT_API_TOKEN` | — | 非回环绑定必填 |
| `CONVERT_STORAGE_DIR` / `CONVERT_WEB_DIR` | 项目内 | 存储 / 前端外置 |
| `CONVERT_TASK_STORE` | `sqlite` | `sqlite` / `json` |
| `CONVERT_MAX_CONCURRENT_BATCHES` | 自动 | 并发上限 1–5 |
| `CONVERT_MAX_UPLOAD_MB` / `CONVERT_MAX_BATCH_MB` | `100` / `500` | 上传限额（单文件 / 单批总量） |
| `CONVERT_MAX_PDF_PAGES` | `200` | PDF→图片 / PDF→PPT 的页数上限（超限会提示先拆分） |
| `CONVERT_MAX_DOCX_PAGES` / `CONVERT_MAX_SCANNED_DOCX_PAGES` | `1500` / `500` | 转 Word 页数上限（超限会报出预计耗时并建议改用 Markdown/纯文本） |
| `CONVERT_CHUNK_WORKERS` | 自动 | PDF→Word 分块并行度：按 CPU 核数与物理内存推导，上限 6（每进程约 0.85 GB、最多占内存 40%；16 核 15 GB 机器取 6）。内存紧张可设 `1` 走单进程；并行因内存被杀时也会自动退回单进程 |
| `CONVERT_CHUNK_PAGES` | 自动 | PDF→Word 单块页数：中等篇幅默认 10 页/块，检出「重页」（单页 ≥200 图或 ≥400 条矢量路径）自动改 5 页/块；>200 页的整份文档仍按 100 页/块 |
| `CONVERT_PDF_FIXED_LAYOUT` | 关 | 设 `1` 时默认走「保留原版式」（页数与源文件一致）；前端选择优先于此开关 |
| `CONVERT_RESULT_TTL_HOURS` / `CONVERT_TASK_RETENTION_HOURS` | `24` / `72` | 结果 / 任务保留 |
| `CONVERT_LOG_LEVEL` / `CONVERT_LOG_FILE` / `CONVERT_LOG_KEEP` | `INFO` / `1` / `30` | 日志 |
| `CONVERT_OFFICE_COM` | `1` | 设 `0` 禁用 WPS / Office 的 COM 导出（会退回 LibreOffice 或内置排版） |
| `CONVERT_OFFICE_HOST` | `1` | 设 `0` 关闭常驻 PowerShell 宿主，退回「一文件一进程」（每个 Office 文件多约 1.5 秒） |
| `CONVERT_OFFICE_HOSTS` | `2` | 空闲宿主保留上限（1–8）；WPS 的 COM 本身串行，调大不会提升 Office 转换吞吐 |
| `CONVERT_FIREWALL` | `1` | 设 `0` 跳过防火墙放行申请（仅建议在已放行或关闭防火墙的机器上用） |
| `CONVERT_OCR_WORKERS` | `1` | OCR 逐页并行度。单页推理已能占满多核，实测在 16 核机器上开 4 路反而更慢；仅在核数多、扫描件页数上百时可试 2 |

完整环境变量、SSRF 与外部后端配置见 [docs/DESIGN.md](docs/DESIGN.md)。

## 性能基线

单机实测（16 逻辑核 / 32 GB，本机装 WPS + Office，`pytest` 同机跑），HTTP 层端到端，每项取 3 次中位数：

| 场景 | 典型文件 | 耗时 |
|---|---|---|
| PDF→TXT（文本层） | 60 页 / 2.5 MB | 0.13 s（约 460 页/秒） |
| PDF→PNG（zoom 1.6） | 60 页 / 2.5 MB | 3.0 s（约 20 页/秒，出 14 MB） |
| PDF→Word（pdf2docx） | 25 页表格 | 6.2 s（约 0.25 秒/页） |
| PDF→Word（pdf2docx，分块并行） | 100 页文本层 | 23.8 s（约 0.24 秒/页，6 进程；含页数守护核验） |
| PDF→Word（超大文档） | 911 页 / 111 MB | 134 s（输出 180 MB，字符召回 0.9996；含文字兜底 pass） |
| PDF→Word（图册型论文） | 54 页 / 35 MB（单页 4955 条矢量路径） | 74.2 s（流式 126 页触发整份固定版式回退） |
| 扫描件 OCR→TXT（1 页证件） | 2304×1920 | 3.2 s |
| 扫描件 OCR→TXT（4 页文档） | 55 行/页 | 12.5 s（约 3.1 秒/页） |
| DOCX→PDF（走 WPS/Office COM） | 1 页 | 3.1 s（首文件；之后每个约 1.6 s） |
| PPTX→PDF（39 MB 含大量图片） | 39 MB | 5.5 s |
| 5 个 DOCX 一次上传 | 5 × 1 页 | 8.1 s（关掉常驻宿主则 15.6 s） |

瓶颈集中在两处：**扫描件 OCR**（单页推理约 2–4 秒，占满多核，靠并行反而更慢）和 **Office COM**（WPS 的 COM 是串行处理，多个文件同时提交也不会更快，但单个文件已从 3.1 秒降到 1.6 秒）。OCR 已通过进程内复用引擎把单页耗时从 5.0 秒降到 3.2 秒；Office 已通过常驻 PowerShell 宿主把每文件固定开销摊掉。PDF→Word 走「按页切片 + 多进程 + zip 级合并」，911 页从 830 秒降到 110 秒；页数守护后新基线见 `docs/baselines/20261217_page_guard_fastcount_and_slim.md` 与 `docs/baselines/perf_20261217_page_guard.md`（`py -3.12 -m tools.bench_perf`）。

## 已知边界

PDF→Word 属「尽力还原」，扫描件与复杂表格公式不保证排版；扫描件转文本会提示先 OCR。**页数优先**：flow 模式转换后会核验输出页数——本机有 WPS / Microsoft Office 时优先直接读取 Word 排版页数（COM `ComputeStatistics`，不再每次整份导出 PDF），否则回退为渲染 PDF 后数页；与源 PDF 不一致时自动回退固定版式（定位式可编辑文本，保留原格式），固定版式仍不一致或解析失败则每页整页原图落版保证页数严格 1:1。页数核验依赖本机 WPS / Microsoft Office / LibreOffice；三者都没有时跳过核验并在日志提示安装。**票据型页面（电子发票 / 行程单等）走独立的「按坐标重建」路径**：框线、列宽、行高、字体、边框颜色、图片位置都取自 PDF 原件，字符召回可达 1.000，见 `docs/DESIGN.md`。加密 PDF 可在「格式转换」页填写打开密码，服务在本地解密后进入转换；密码不写入任务元数据。公式候选一律标「需人工校对」，不等于模型保证。非 Windows 无内置 OCR，需装 Tesseract / RapidOCR。任务取消为协作式，外部子进程只能在任务边界生效。

## 测试

```bash
py -3.12 -m pip install -e .[dev]
py -3.12 -m pytest
py -3.12 -m ruff check convert_tool tests tools main.py build_server.py
py -3.12 -m ruff format --check convert_tool tests tools main.py build_server.py
py -3.12 -m mypy convert_tool
```

Linux / macOS 把 `py -3.12` 换成 `python3.12`。仓库自带 `.githooks/pre-commit`，克隆后执行一次 `git config core.hooksPath .githooks` 即可让提交自动跑上面的 lint / 格式 / 类型三项检查。测试设计见 [docs/TEST_DESIGN.md](docs/TEST_DESIGN.md)；受限沙箱下 ASGI / 真实 TCP 端到端用例自动跳过（说明见 [docs/DESIGN.md](docs/DESIGN.md)），常规机器正常执行。前端真实渲染测试 `tests/test_frontend_render.py` 需要 Chrome / Edge / Chromium，找不到时自动跳过；可用 `CONVERT_TEST_BROWSER` 指定浏览器路径。

## 扩展一种新的转换

1. 在 `infrastructure/converters/` 新增适配器，实现 `Converter.convert(context)`；
2. 在 `factory.py` 增加一行 `register(...)`，按需标注 `quality` 与 `available`；
3. 完成——领域 / 应用 / 接口 / 前端均无需修改，前端自动从 `/api/transformations` 读到新能力。

## 移植到其他电脑

优先使用「打包分发（目标电脑免 Python）」的 `dist/文档转换服务/` 整个目录：目标机不装 Python、不跑 `pip install`，双击即用。若要源码迁移，则复制整个项目目录（含 `.` 隐藏文件）+ 装 Python 3.12 + 双击 `run.bat`，**通常什么都不用改**：解释器 / 并发 / 存储 / 端口 / LibreOffice / WPS / Office / Tesseract 均自动探测适配。跨平台注意：非 Windows 需装 `tesseract-ocr`（含 `chi_sim`）或 `rapidocr-onnxruntime`；首次装依赖与下载模型权重需网络，运行期可离线。

## 归档文档

能力审计、PDF 支持矩阵、专项分析与 P0–P4 演进路线见 [docs/archive/CAPABILITY_AUDIT_2026-11-14.md](docs/archive/CAPABILITY_AUDIT_2026-11-14.md)（归档快照，原始审计数据不随代码改写）。